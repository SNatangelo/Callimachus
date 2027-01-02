# core/resolve/user_sources.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Safe ingestion of user supplied full texts and abstracts.

This module is deliberately separate from :mod:`core.parse`: an HTML abstract is
metadata/landing-page input, not a document-format parser input.  It never imports
or executes page JavaScript and never makes network requests.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
from functools import cached_property
from html.parser import HTMLParser
from itertools import islice
from pathlib import Path
import logging

from core.fetch.admission import accepted_page, identity_warnings
from core.fetch.storage import content_store
from core.fetch.storage.content_store_library import LibraryIdentityConflict
from core.fetch.storage.fetch_library import _library_ref_for_resolution, library_resolution
from core.parse.html_tree import named_as_furniture
from . import sources
from .user_title import compare_declared_title, phrase_of, tokens_of

TIERS = ("fulltext", "abstract")
OUTCOMES = (
    "accepted_abstract", "accepted_fulltext", "duplicate", "identity_mismatch",
    "abstract_section_missing", "challenge_or_login_page", "insufficient_identity",
    "needs_manual_confirmation", "unreadable")
# A "Main" line heads a Nature article's body only after a finished sentence, a blank line or a
# heading mark: elsewhere it is a word of a wrapped line, as in "Main Outcomes and Measures".
_MAIN_HEADING = (
    r"(?:[.!?)\]][\"'”’)\]]*[\s\d,–-]*\n|\n[ \t\r]*\n|(?=^[ \t]*#))(?P<main>[ \t]*(?:#{1,6}[ \t]*)?(?-i:Main|MAIN))"
    r"(?![\s:\-]*(?:(?-i:[a-z])|(?:outcome|result|measure|finding)s?\b))[ \t]*[:\-]?[ \t\r]*$")


def ensure_user_source_dirs(run_dir: str | os.PathLike[str]) -> dict[str, str]:
    """Create and return the user-facing tier directories (idempotently)."""
    root = Path(run_dir) / "user_sources"
    result = {tier: str(root / ("fulltexts" if tier == "fulltext" else "abstracts")) for tier in TIERS}
    for path in result.values():
        Path(path).mkdir(parents=True, exist_ok=True)
    return result


def _provided_dir(run_dir: str, tier: str) -> Path:
    name = "fulltexts" if tier == "fulltext" else "abstracts"
    nested = Path(run_dir) / "sources" / "provided" / name
    nested.mkdir(parents=True, exist_ok=True)
    return nested


def archive_original(run_dir: str, path: str, *, ref: dict, tier: str) -> dict:
    """Archive a supplied original in its current tier folder."""
    nested = _provided_dir(run_dir, tier)
    base = f"{ref.get('ref_number', ref.get('id'))}_{os.path.basename(path)}"
    nested_path = nested / base
    if not nested_path.exists():
        shutil.copyfile(path, nested_path)
    return {"stored_as": str(nested_path.relative_to(run_dir)).replace(os.sep, "/")}


def _norm(value: object) -> str:
    return re.sub(r"\s+", " ", html.unescape(str(value or ""))).strip().lower()


def _plain_text(value: object) -> str:
    """Drop markup/script payloads from metadata supplied as HTML fragments."""
    text = html.unescape(str(value or ""))
    text = re.sub(r"(?is)<\s*(?:script|style)[^>]*>.*?<\s*/\s*(?:script|style)\s*>", " ", text)
    text = re.sub(r"(?s)<[^>]*>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _challenge_marker(text: str) -> bool:
    """Recognize strong access-gate language, not ordinary prose mentioning access."""
    lowered = _norm(text)
    return bool(re.search(
        r"\b(?:access\s+denied|please\s+(?:log\s*in|sign\s+in)|"
        r"(?:log|sign)\s+in\s+to\s+(?:continue|access)|captcha|"
        r"verify\s+you\s+are\s+human|enable\s+javascript|checking\s+your\s+browser|"
        r"security\s+check|unusual\s+traffic|cloudflare)\b",
        lowered,
    ))


def _visible_raw_html(raw: str) -> str:
    """Return visible HTML text before structural sanitization.

    Page chrome is intentionally retained here: a challenge in a header or nav
    must win, while executable/style payloads must not be treated as visible.
    """
    without_payloads = re.sub(
        r"(?is)<\s*(?:script|style)[^>]*>.*?<\s*/\s*(?:script|style)\s*>",
        " ", raw,
    )
    return re.sub(r"(?s)<[^>]*>", " ", without_payloads)


def _doi(value: object) -> str | None:
    match = re.search(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", _norm(value), re.I)
    return match.group(0).rstrip(".,;)").lower() if match else None


class _HTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.jsonld: list[str] = []
        self._stack: list[str] = []
        self._skip_stack: list[bool] = []
        self._skip = 0
        self._json = False
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower(); attrs = {str(k).lower(): str(v or "") for k, v in attrs}
        self._stack.append(tag)
        chrome_marker = named_as_furniture(tag, attrs.get("class", ""), attrs.get("id", ""))
        marked_skip = tag in {"script", "style", "nav", "footer", "form", "aside", "header"} or bool(chrome_marker)
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self._skip_stack.append(marked_skip)
        if marked_skip:
            self._skip += 1
        if tag == "script" and "ld+json" in attrs.get("type", "").lower():
            self._json = True
        if tag == "meta":
            key = (attrs.get("name") or attrs.get("property") or attrs.get("itemprop") or "").lower()
            if key and attrs.get("content"):
                self.meta.setdefault(key, []).append(attrs["content"])

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script" and self._json:
            self._json = False
        if self._skip_stack and self._skip_stack.pop() and self._skip:
            self._skip -= 1
        if self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._json:
            self.jsonld.append(data)
        elif not self._skip:
            self._parts.append(data)

    @property
    def text(self) -> str:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(x.strip() for x in self._parts if x.strip())).strip()


def _jsonld_values(parser: _HTML) -> dict:
    values = {}
    for raw in parser.jsonld:
        try:
            item = json.loads(raw.strip())
        except (TypeError, ValueError):
            continue
        items = item if isinstance(item, list) else [item]
        for obj in items:
            if isinstance(obj, dict):
                for key in ("abstract", "name", "headline", "datePublished", "author", "identifier"):
                    if key in obj and key not in values:
                        values[key] = obj[key]
    return values


def _explicit_abstract(parser: _HTML, values: dict) -> tuple[str | None, str | None]:
    for key in ("citation_abstract", "dc.description.abstract", "dcterms.abstract"):
        if parser.meta.get(key):
            return _plain_text(parser.meta[key][0]), key
    if values.get("abstract"):
        return _plain_text(values["abstract"]), "jsonld_abstract"
    text = parser.text
    match = re.search(r"(?im)^\s*abstract\s*[:\-]?\s*$", text)
    if not match:
        match = re.search(r"(?is)\babstract\s*[:\-]\s+", text)
    if not match:
        return None, None
    tail = text[match.end():]
    # Background/Methods/Results/Conclusions are common structured-abstract
    # subsections and must remain part of the abstract.  Introduction and later
    # headings mark the article body; keywords and references are never abstract.
    # So does a publisher's notice that the rest is for subscribers.
    boundary = re.search(
        r"(?im)^\s*(?:(?:keywords?|introduction|references?|bibliography|access options"
        r"|similar content being viewed by others)\s*[:\-]?\s*$"
        r"|this is a preview of subscription content\b)|" + _MAIN_HEADING, tail)
    return (tail[:boundary.start(boundary.lastgroup or 0)] if boundary else tail).strip(), "abstract_section"


def extract_abstract_section(text: str) -> tuple[str | None, str | None]:
    """Extract an explicitly headed abstract from copied TXT/Markdown text.

    A bare abstract is intentionally not accepted: without a heading there is no
    safe way to distinguish it from an arbitrary note or a truncated page.
    """
    text = html.unescape(text or "")
    match = re.search(r"(?im)^\s{0,3}(?:#{1,6}\s*)?abstract\s*[:\-]?\s*$", text)
    if not match:
        return None, None
    tail = text[match.end():]
    boundary = re.search(
        r"(?im)^\s{0,3}(?:#{1,6}\s*)?(?:keywords?|introduction|references?|bibliography"
        r"|similar content being viewed by others)\s*[:\-]?\s*$|" + _MAIN_HEADING, tail)
    return (tail[:boundary.start(boundary.lastgroup or 0)] if boundary else tail).strip(), "abstract_section"


def _meta_identity(parser: "_HTML", values: dict | None = None) -> dict:
    """Build an identity dict (doi/pmid/title/year/author) from a page's <meta>
    tags and JSON-LD, independent of whether an abstract section was found.

    Shared by the abstract-tier extractor below and by :func:`html_meta_identity`
    (the fulltext-tier path), so both tiers read a publisher's declared
    citation_doi/citation_pmid the same way."""
    values = _jsonld_values(parser) if values is None else values
    json_identifier = values.get("identifier")
    if isinstance(json_identifier, dict):
        json_identifier = json_identifier.get("value")
    json_author = values.get("author")
    if isinstance(json_author, list):
        json_author = " ".join(
            str(item.get("family") or item.get("name") or item) if isinstance(item, dict) else str(item)
            for item in json_author
        )
    elif isinstance(json_author, dict):
        json_author = json_author.get("family") or json_author.get("name")
    identity = {
        "doi": _doi((parser.meta.get("citation_doi") or [json_identifier or None])[0]),
        "pmid": (parser.meta.get("citation_pmid") or parser.meta.get("pmid") or [None])[0],
        "title": (parser.meta.get("citation_title") or [values.get("name") or values.get("headline") or ""])[0],
        "year": None,
        "author": " ".join(parser.meta.get("citation_author") or []) or str(json_author or ""),
    }
    date = (parser.meta.get("citation_publication_date") or [values.get("datePublished") or ""])[0]
    year = re.search(r"\b(19|20)\d{2}\b", str(date))
    identity["year"] = int(year.group(0)) if year else None
    return identity


def _publisher_citation_metadata(html_text: str) -> dict[str, list[str]]:
    """Read only native ``citation_*`` fields from an already-fetched HTML page.

    Network access belongs to the resolver's audited HTTP layer. This private
    extractor deliberately returns the repeated raw meta values so callers can
    reject missing or ambiguous publisher assertions rather than guessing from
    page prose or JSON-LD.
    """
    if not isinstance(html_text, str) or not html_text.strip():
        return {}
    if _challenge_marker(_visible_raw_html(html_text)):
        return {}
    try:
        parser = _HTML()
        parser.feed(html_text)
        parser.close()
    except (TypeError, ValueError):
        return {}
    fields = (
        "citation_doi",
        "citation_title",
        "citation_author",
        "citation_publication_date",
        "citation_journal_title",
        "citation_volume",
        "citation_issue",
        "citation_firstpage",
        "citation_lastpage",
        "citation_article_type",
    )
    return {
        field: [str(value).strip() for value in parser.meta[field] if str(value).strip()]
        for field in fields
        if parser.meta.get(field)
    }


def html_meta_identity(path: str) -> dict:
    """Extract declared identity (doi/pmid/title/year/author) from an HTML file's
    <meta> tags and JSON-LD, without requiring an explicit abstract section.

    Used by the FULLTEXT ingest/map path: a publisher's citation_doi/citation_pmid
    meta tags are the authoritative identity even when the canonical article body
    text (the manuscript extractor's stdlib HTML->text conversion) never repeats
    the DOI in its prose. Returns {} for an unreadable file rather than raising —
    callers treat a missing identity as "nothing declared", not as an error."""
    try:
        raw = Path(path).read_bytes()
        decoded = raw.decode("utf-8", errors="replace")
        parser = _HTML(); parser.feed(decoded); parser.close()
    except (OSError, UnicodeError, ValueError):
        return {}
    return _meta_identity(parser)


def extract_abstract_html(path: str) -> dict:
    """Return sanitized abstract and identity metadata from an HTML file."""
    try:
        raw = Path(path).read_bytes()
        decoded = raw.decode("utf-8", errors="replace")
        if _challenge_marker(_visible_raw_html(decoded)):
            return {"outcome": "challenge_or_login_page", "identity": {}}
        parser = _HTML(); parser.feed(decoded); parser.close()
    except (OSError, UnicodeError, ValueError) as exc:
        return {"outcome": "unreadable", "error": str(exc)}
    if _challenge_marker(parser.text):
        return {"outcome": "challenge_or_login_page", "identity": {}}
    values = _jsonld_values(parser)
    abstract, signal = _explicit_abstract(parser, values)
    if abstract and _challenge_marker(abstract):
        return {"outcome": "challenge_or_login_page", "identity": {}}
    identity = _meta_identity(parser, values)
    abstract_marker = re.search(r"(?im)^\s*abstract\s*[:\-]?\s*$", parser.text)
    identity["identity_text"] = parser.text[:abstract_marker.start()] if abstract_marker else ""
    if not abstract:
        return {"outcome": "abstract_section_missing", "identity": identity}
    return {"outcome": "ok", "text": abstract, "identity": identity, "signal": signal}


def _identifier_in_body(text: str, identifier: str, *, bibliography_only: bool = True) -> bool:
    if not identifier:
        return False
    # HTML-to-text extraction may put the heading after the preceding paragraph
    # rather than on a fresh line; treat either layout as the bibliography boundary.
    before_refs = re.split(r"(?i)\b(?:references|bibliography)\b", text, maxsplit=1)[0]
    return identifier.lower() in (before_refs if bibliography_only else text).lower()


class UserText:
    """One supplied text with its metadata, to be checked against many references.

    Matching a folder compares every file with every reference, and normalising
    a whole document is the slow part. What depends only on the file is computed
    here once, when first needed. It holds its own text and metadata, so it
    cannot be paired with another file's.
    """

    def __init__(self, text: str, metadata: dict | None = None):
        self._text = text
        self._metadata = dict(metadata or {})

    @cached_property
    def _found_doi(self) -> str | None:
        return _doi(self._metadata.get("doi") or self._text)

    @cached_property
    def _body(self) -> str:
        metadata = self._metadata
        identity_text = " ".join(
            [self._text, str(metadata.get("identity_text") or ""),
             str(metadata.get("title") or ""), str(metadata.get("author") or ""),
             str(metadata.get("year") or "")]
        )
        visible = sources._identity_visible_text(identity_text)
        return re.split(r"(?i)\b(?:references|bibliography)\b", visible, maxsplit=1)[0]

    @cached_property
    def _body_tokens(self) -> frozenset[str]:
        return frozenset(sources._identity_distinctive_tokens(self._body))

    @cached_property
    def _body_phrase(self) -> str:
        return sources._identity_comparison_phrase(self._body)

    def corroborate(self, ref: dict, *, assigned: bool = False) -> tuple[str | None, float, str | None]:
        """Conservative user identity gate; returns signal, score, rejection reason.

        ``assigned``: a person gave this file to this reference, so whatever
        title the file declares for itself may stand for the cited one.
        """
        metadata = self._metadata
        ref_doi = _doi(ref.get("doi")); found_doi = self._found_doi
        if ref_doi and found_doi and ref_doi != found_doi:
            return "doi", 0.0, "identity_mismatch"
        if ref_doi and found_doi == ref_doi and (
            metadata.get("doi") or _identifier_in_body(self._text, ref_doi)
        ):
            return "doi", 1.0, None
        ref_pmid = _norm(ref.get("pmid")); found_pmid = _norm(metadata.get("pmid"))
        if ref_pmid and found_pmid and ref_pmid == found_pmid:
            return "pmid", 1.0, None
        # Never use a DOI appearing only after a bibliography boundary as corroboration.
        title_candidates = [ref.get("title") or ref.get("raw_entry") or ""]
        # The file's own title is always found in the file, so it counts only
        # when the reference holds it too; otherwise any page with the same
        # author and year would be linked to the reference.
        declared = str(metadata.get("title") or "")
        alternates = list(ref.get("alternate_titles") or []) if declared else []
        title_candidates.extend(alternates)
        named = conflict = False
        if declared and not assigned:
            named, conflict = compare_declared_title(
                declared, str(ref.get("title") or ""), alternates, str(ref.get("raw_entry") or ""))
        if declared and (assigned or named):
            title_candidates.append(declared)
        body, got = self._body, self._body_tokens
        overlap = max(
            (len(tokens_of(title) & got) / max(len(tokens_of(title)), 1)
             for title in (str(written) for written in title_candidates if written)),
            default=0.0,
        )
        author_ok, year_ok = self._author_and_year(ref)
        if overlap >= 0.75 and author_ok and year_ok and not conflict:
            return "title_author_year", round(overlap, 3), None
        score = round(overlap, 3)
        # ``ingest`` reads the score alone: a page whose title is the problem
        # must stay below every threshold that links a file.
        if declared and not assigned and (conflict or overlap < 0.75):
            score = min(score, 0.5)
        if overlap >= 0.55 or (author_ok and year_ok):
            return "tokens", score, "needs_manual_confirmation"
        return "tokens", score, "insufficient_identity"

    def _author_and_year(self, ref: dict) -> tuple[bool, bool]:
        author_phrase = phrase_of(str(ref.get("ay_surname") or ""))
        year = str(ref.get("year") or "")
        author_ok = not author_phrase or f" {author_phrase} " in f" {self._body_phrase} "
        return author_ok, not year or bool(re.search(rf"(?<!\d){re.escape(year)}(?!\d)", self._body))

    def only_by_author_and_year(self, refs: list[dict]) -> dict | None:
        """The one reference whose author and year the file shows, or none."""
        matching = (ref for ref in refs if ref.get("ay_surname") and ref.get("year")
                    and all(self._author_and_year(ref))
                    and self.corroborate(ref)[2] != "identity_mismatch")
        shown = list(islice(matching, 2))
        return shown[0] if len(shown) == 1 else None


def corroborate_user(ref: dict, text: str, metadata: dict | None = None, *,
                     assigned: bool = False) -> tuple[str | None, float, str | None]:
    """``UserText.corroborate`` for a single reference."""
    return UserText(text, metadata).corroborate(ref, assigned=assigned)


def holds_program_text(run_dir: str, ref: dict, *, tier: str) -> bool:
    """Whether the run holds a ``tier`` text the program matched to the cited work.

    A user file that would take its place is stored only once the user accepts
    the warning, so a checked text is never replaced silently.
    """
    return any(
        entry.get("ref_id") == ref.get("id") and entry.get("tier") == tier
        and entry.get("mapping") != "operator_attested"
        for entry in sources.load_manifest(run_dir).get("entries", [])
    )


def attested_abstract_rejection(ref: dict, text: str, metadata: dict | None) -> dict | None:
    """An abstract whose DOI or PMID names another work: the user must accept the warning."""
    signal, _score, failure = corroborate_user(ref, text, metadata)
    ref_pmid, found_pmid = _norm(ref.get("pmid")), _norm((metadata or {}).get("pmid"))
    # A DOI that matches the cited one outweighs a mistyped cited PMID.
    doi_confirmed = signal == "doi" and failure is None and bool(_doi((metadata or {}).get("doi")))
    pmid_conflict = bool(ref_pmid and found_pmid and ref_pmid != found_pmid) and not doi_confirmed
    if failure != "identity_mismatch" and not pmid_conflict:
        return None
    return {"outcome": "identity_mismatch",
            "signal": signal if failure == "identity_mismatch" else "pmid", "score": 0.0,
            "reason": "the file identifies a different work than the cited one"}


def identity_view(ref: dict, resolve_result: dict | None = None) -> dict:
    """Overlay identifiers/title/year validated by the repository resolver."""
    view = dict(ref or {})
    rr = resolve_result or {}
    for key in ("canonical_doi", "canonical_pmid", "doi", "pmid"):
        if rr.get(key) and not view.get(key.replace("canonical_", "")):
            view[key.replace("canonical_", "")] = rr[key]
    ident = rr.get("resolved_identifier") or {}
    if isinstance(ident, dict) and ident.get("value"):
        typ = str(ident.get("type") or "").lower()
        if typ == "doi" and not view.get("doi"):
            view["doi"] = ident["value"]
        elif typ == "pmid" and not view.get("pmid"):
            view["pmid"] = ident["value"]
    for validation in rr.get("identifier_validations") or []:
        if not isinstance(validation, dict):
            continue
        value = validation.get("value") or validation.get("identifier")
        typ = str(validation.get("type") or validation.get("scheme") or "").lower()
        if value and typ == "doi" and not view.get("doi"):
            view["doi"] = value
        if value and typ == "pmid" and not view.get("pmid"):
            view["pmid"] = value
    if not view.get("doi"):
        for item in (rr.get("fulltext_links") or []) + (rr.get("auxiliary_fulltext_links") or []):
            value = item.get("url") if isinstance(item, dict) else item
            doi = _doi(value)
            if doi:
                view["doi"] = doi
                break
    basis = str((rr.get("evidence_profile") or {}).get("resolution_basis") or "").casefold()
    has_identifier = bool(
        rr.get("canonical_doi") or rr.get("canonical_pmid") or rr.get("doi") or rr.get("pmid")
        or rr.get("resolved_identifier") or rr.get("identifier_validations")
    )
    high_confidence_basis = basis in {"identifier", "metadata_search", "high_confidence", "validated"}
    if rr.get("matched_title") and rr.get("status") == "resolved" and (has_identifier or high_confidence_basis):
        view.setdefault("alternate_titles", []).append(rr["matched_title"])
    evidence = rr.get("evidence_profile") or {}
    for candidate in (evidence.get("metadata_match") or {}, evidence.get("best_candidate") or {}):
        if not view.get("year") and candidate.get("matched_year"):
            view["year"] = candidate["matched_year"]
    return view


def read_user_source(path: str, *, tier: str) -> dict:
    """Read one supplied source and return sanitized text plus identity metadata."""
    ext = Path(path).suffix.lower()
    if tier == "abstract" and ext in {".html", ".htm"}:
        return extract_abstract_html(path)
    try:
        raw_text, _fmt, _ = __import__("core.parse.extract", fromlist=["extract_text"]).extract_text(path)
    except Exception as exc:
        return {"outcome": "unreadable", "error": str(exc)}
    if tier == "abstract" and ext in {".txt", ".md", ".markdown"}:
        if _challenge_marker(raw_text):
            return {"outcome": "challenge_or_login_page"}
        text, signal = extract_abstract_section(raw_text)
        if not text:
            return {"outcome": "abstract_section_missing"}
        header = re.split(r"(?i)\b(?:references|bibliography)\b", raw_text, maxsplit=1)[0]
        pmid_match = re.search(r"(?i)\bpmid\s*[:#]?\s*(\d+)\b", header)
        return {"outcome": "ok", "text": text, "identity": {
            "section_signal": signal, "doi": _doi(header),
            "pmid": pmid_match.group(1) if pmid_match else None,
            "identity_text": header,
        }}
    return {"outcome": "ok", "text": raw_text, "identity": {}}


def ingest_file(
    run_dir: str,
    ref: dict,
    path: str,
    *,
    tier: str = "fulltext",
    supplied_by: str = "user",
    supplied_via: str | None = None,
    source_ref: str | None = None,
    identity_attested: bool = False,
    resolve_result: dict | None = None,
    accepted_identity_warnings: tuple[str, ...] = (), accepted_page_doi: str | None = None,
) -> dict:
    """Admit one explicit user source through the tier-specific identity gate.

    ``supplied_via`` and ``source_ref`` are retained as immutable provenance for
    controlled callers such as guided Fetch.  They do not affect corroboration.
    """
    if tier not in TIERS:
        raise ValueError(f"unsupported user tier: {tier}")
    if type(identity_attested) is not bool:
        raise ValueError("identity_attested must be boolean")
    ensure_user_source_dirs(run_dir)
    ext = Path(path).suffix.lower()
    parsed = read_user_source(path, tier=tier)
    if parsed.get("outcome") != "ok":
        return {"outcome": parsed.get("outcome", "unreadable"), "file": path,
                "ref_id": ref.get("id"), "ref_number": ref.get("ref_number"),
                **({"error": parsed["error"]} if parsed.get("error") else {})}
    text, metadata = parsed["text"], parsed.get("identity") or {}
    if identity_attested and not (
        supplied_by == "user"
        and isinstance(supplied_via, str)
        and supplied_via.startswith("controlled_task_answer:")
    ):
        raise ValueError("identity attestation requires authenticated controlled task provenance")
    attested = identity_attested
    if attested:
        signal, score, failure = "operator_confirmation", 1.0, None
    else:
        # The caller chose the reference; only an agent's choice is not a person's.
        signal, score, failure = corroborate_user(
            ref, text, metadata,
            assigned=supplied_by == "user" or supplied_by.startswith("operator:"))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    manifest = sources.load_manifest(run_dir)
    held = [e for e in manifest.get("entries", []) if e.get("ref_id") == ref.get("id")
            and e.get("tier") == tier and e.get("sha256") == digest]
    if failure:
        return {"outcome": failure, "file": path, "signal": signal, "score": score,
                "ref_id": ref.get("id"), "ref_number": ref.get("ref_number")}
    # A file naming another work, a replaced matched text and Resolve's own
    # doubts are stored only once the user accepts each warning.
    foreign, accepted_identity_warnings, uncovered = accepted_page.for_abstract(
        accepted_page_doi, metadata, attested and tier == "abstract" and (
            attested_abstract_rejection(ref, text, metadata) is not None), accepted_identity_warnings)
    if held and attested:
        # A held user-attested copy stands only if it accepted every warning
        # raised now: otherwise the user re-accepts with the same file.
        raised = identity_warnings.raised_for_user_text(
            run_dir, ref, resolve_result, tier=tier, foreign=foreign)
        held = [e for e in held if e.get("identity_status") != "operator_attested"
                or ((accepted := identity_warnings.accepted_on_text(
                    e.get("accepted_identity_warnings"))) is not None
                    and not identity_warnings.unaccepted(raised, accepted))]
    # A copy of the text the run already holds replaces nothing.
    if held:
        return {"outcome": "duplicate", "file": path, "signal": signal, "score": score,
                "ref_id": ref.get("id"), "ref_number": ref.get("ref_number")}
    warned, refused = identity_warnings.check_user_text(
        run_dir, ref, resolve_result, tier=tier, foreign=foreign, attested=attested,
        accepted=accepted_identity_warnings,
        detail={"file": path, "ref_id": ref.get("id"), "ref_number": ref.get("ref_number"), **uncovered})
    if refused is not None:
        return refused
    archived = archive_original(run_dir, path, ref=ref, tier=tier)
    # Declared identifiers nothing verified (a missing resolve result means
    # unresolved) must not become Library work columns or aliases.
    library_ref = _library_ref_for_resolution(
        identity_view(ref, resolve_result),
        library_resolution(run_dir, ref["id"], resolve_result))
    provenance_via = supplied_via or f"user_{tier}"
    try:
        flat = sources.store_provided_raw(run_dir, path, ref=ref)
        from core.app.library import catalog, metadata as library_metadata

        metadata_fields = library_metadata.metadata_from_resolution(resolve_result)
        provenance = library_metadata.provenance_from_resolution(resolve_result)
        provenance.update({
            "kind": tier,
            "provider": "user_source",
            "method": "manual_ingest",
            "supplied_by": supplied_by,
            "supplied_via": provenance_via,
            "content_sha256": content_store._sha256_file(path),
        })
        if source_ref and str(source_ref).startswith(("http://", "https://")):
            provenance["source_url"] = source_ref
        # The user's file confirms the identity for this run; the cross-run
        # Library is a side effect. A reference with no stable identity
        # (store_text records why) or one the Library refuses as a conflict
        # keeps its text in this run, and its row records the reason.
        library_item_id = None
        record_in_library, library_skip_reason = True, None
        if warned:
            # Later runs would reuse it as the cited work without the warnings.
            record_in_library, library_skip_reason = False, "identity_warning_accepted"
        elif content_store._primary_identity(library_ref) is not None:
            try:
                catalog.record_work(
                    run_dir,
                    library_ref,
                    metadata=metadata_fields,
                    archive_ref=library_ref,
                    # Resolve owns the durable validated snapshot. Manual source
                    # admission adds metadata and an original without rewriting it.
                    resolution=None,
                    provenance=provenance,
                )
                archived_library_item = content_store.archive_user_original(
                    run_dir,
                    path,
                    ref=library_ref,
                    supplied_via=provenance_via,
                    supplied_by=supplied_by,
                    file_format="html" if ext in {".html", ".htm"} else None,
                    move=False,
                )
            except LibraryIdentityConflict as exc:
                logging.getLogger(__name__).warning(
                    "Library write refused for %s: %s; the user source is stored "
                    "in this run only", ref.get("id"), exc,
                )
                record_in_library, library_skip_reason = False, "identity_conflict"
            else:
                if not isinstance(archived_library_item, dict) or not archived_library_item.get("library_item_id"):
                    raise RuntimeError("Library did not archive the accepted original source")
                library_item_id = archived_library_item["library_item_id"]
        entry = sources.store_text(
            run_dir, ref, tier, "user", text,
            source_ref=source_ref or flat or os.path.abspath(path),
            mapping=("operator_attested" if attested else
                     "deterministic" if signal in {"doi", "pmid"} else "model_corroborated"),
            signal=signal, score=score, supplied_by=supplied_by, supplied_via=provenance_via,
            identity_status=("operator_attested" if attested else "exact_identifier" if signal in {"doi", "pmid"}
                             else "externally_corroborated_text"),
            identity_note=(identity_warnings.identity_note(warned)
                           if attested else "user supplied text matched the resolved DOI/PMID"
                           if signal in {"doi", "pmid"}
                           else "user supplied text corroborated by title, author and year"),
            file_format=("html" if ext in {".html", ".htm"} else None),
            library_item_id=library_item_id,
            library_ref=library_ref,
            record_in_library=record_in_library,
            library_skip_reason=library_skip_reason,
            accepted_identity_warnings=warned,
        )
    except Exception as exc:
        return {"outcome": "unreadable", "file": path, "error": str(exc)}
    return {"outcome": "accepted_" + tier, "file": path, "ref_id": ref.get("id"),
            "ref_number": ref.get("ref_number"), "stored_as": entry["stored_as"],
            "provided_as": archived["stored_as"], "signal": signal, "score": score,
            "identity_status": entry.get("identity_status"),
            "identity_note": entry.get("identity_note")}


def directory_files(directory: str, *, tier: str) -> list[str]:
    """The files ``ingest_directory`` reads, in its order."""
    allowed = ({".html", ".htm", ".txt", ".md", ".markdown"} if tier == "abstract"
               else set(__import__("core.parse.extract", fromlist=["supported_extensions"]).supported_extensions()))
    paths = [os.path.join(directory, name) for name in sorted(os.listdir(directory))]
    return [path for path in paths
            if os.path.isfile(path) and Path(path).suffix.lower() in allowed]


def _already_stored(entries: list[dict], ref_by_id: dict[str, dict], tier: str, text: str) -> dict | None:
    """The duplicate row for a file whose text an earlier run linked here."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    for entry in entries:
        ref = ref_by_id.get(entry.get("ref_id"))
        if ref and entry.get("tier") == tier and entry.get("sha256") == digest:
            return {"outcome": "duplicate", "ref_id": entry["ref_id"], "ref_number": ref.get("ref_number"),
                    "signal": entry.get("match_signal") or "tokens", "score": float(entry.get("match_score") or 0.0)}
    return None


def scored_refs(refs: list[dict], parsed: dict, supplied: UserText | None = None) -> tuple[list[tuple], list[str]]:
    """The references a read file corroborates, best first, and why the others do not."""
    candidates, failures = [], []
    supplied = supplied or UserText(parsed["text"], parsed.get("identity"))
    for ref in refs:
        sig, score, failure = supplied.corroborate(ref)
        if not failure:
            candidates.append((score, sig, ref))
        else:
            failures.append(failure)
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates, failures


def automatic_ref(candidates: list[tuple], threshold: float) -> dict | None:
    """The one reference a folder file goes to by itself, or none."""
    tied = len(candidates) > 1 and candidates[0][0] == candidates[1][0]
    if not candidates or tied or candidates[0][0] < threshold:
        return None
    return candidates[0][2]


def ingest_directory(run_dir: str, ref_by_id: dict[str, dict], directory: str, *, tier: str = "fulltext",
                     auto_threshold: float = sources.AUTO_THRESHOLD,
                     resolve_by_id: dict[str, dict] | None = None) -> list[dict]:
    refs = list((ref_by_id or {}).values())
    results = []
    entries = None  # the manifest, read again only after a file may have changed it
    for path in directory_files(directory, tier=tier):
        parsed = read_user_source(path, tier=tier)
        if parsed.get("outcome") != "ok":
            results.append({"outcome": parsed.get("outcome", "unreadable"), "file": path,
                            "ref_id": None, "ref_number": None})
            continue
        supplied = UserText(parsed["text"], parsed.get("identity"))
        candidates, failures = scored_refs(refs, parsed, supplied)
        # A score tie does not identify which citation the file belongs to.
        # Even when tied refs share an identifier, keep the directory API
        # conservative and require explicit mapping; this avoids silently
        # duplicating one supplied source across references.
        ref = automatic_ref(candidates, auto_threshold)
        # A rule that now asks first must not ask again about a file it already took.
        if not ref and entries is None:
            entries = sources.load_manifest(run_dir).get("entries", [])
        stored = None if ref else _already_stored(entries, ref_by_id, tier, parsed["text"])
        if stored:
            results.append({**stored, "file": path})
            continue
        if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            results.append({"outcome": "needs_manual_confirmation", "file": path,
                            "ref_id": None, "ref_number": None,
                            "score": candidates[0][0], "reason": "top_score_tie"})
            continue
        if ref is None:
            if not candidates and failures and len(set(failures)) == 1:
                outcome = failures[0]
            else:
                outcome = "needs_manual_confirmation"
            likely, score = (candidates[0][2], candidates[0][0]) if candidates else (None, 0.0)
            if likely is None and outcome == "needs_manual_confirmation":
                likely = supplied.only_by_author_and_year(refs)
                score = supplied.corroborate(likely)[1] if likely else 0.0
            results.append({"outcome": outcome, "file": path,
                            "ref_id": likely.get("id") if likely else None,
                            "ref_number": likely.get("ref_number") if likely else None,
                            "score": score})
        else:
            results.append(ingest_file(
                run_dir,
                ref,
                path,
                tier=tier,
                resolve_result=(resolve_by_id or {}).get(ref.get("id")),
            ))
            entries = None
    return results
