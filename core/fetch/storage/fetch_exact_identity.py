#!/usr/bin/env python3
# core/fetch/storage/fetch_exact_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Exact identity probes (DOI, arXiv, ACL, author copy) for fetch storage."""

from __future__ import annotations

import re
import urllib.parse
import unicodedata

try:
    from core.resolve import sources as _sources
    from core.resolve.sources_identity_probe import _surname_phrase_in_text
except ImportError:
    import sources as _sources
    from resolve.sources_identity_probe import _surname_phrase_in_text

from core.fetch.storage.fetch_ids import (
    _acl_id,
    _arxiv_id,
    _candidate_identifiers,
    _doi_values_in_text,
    _normalise_doi,
    _resolve_has_hard_identity_conflict,
    _resolved_doi_values,
)
from core.shared.url_text import parse_url


def _doi_anchored_resolved_candidate_probe(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    document_identity_text: str,
) -> dict | None:
    """Confirm a resolved candidate only at the closed DOI/title boundary.

    This exception repairs a contaminated parsed title only after the ordinary
    citation-owned probe was inconclusive.  It is intentionally not a general
    resolver-title fallback: the citation, resolved record, candidate context,
    and document front matter must all independently carry the same DOI.
    """
    context = candidate_context or {}
    candidate_title = str(context.get("title") or "").strip()
    matched_title = str(resolve_result.get("matched_title") or "").strip()
    citation_doi = _normalise_doi(ref.get("doi"))
    candidate_doi = _normalise_doi(_candidate_identifiers(context).get("doi"))
    resolved_dois = _resolved_doi_values(resolve_result)
    if (
        resolve_result.get("status") != "resolved"
        or resolve_result.get("resolution_basis") != "doi"
        or not citation_doi
        or not candidate_doi
        or resolved_dois != {citation_doi}
        or candidate_doi != citation_doi
        or not candidate_title
        or _sources._norm(candidate_title) != _sources._norm(matched_title)
        or context.get("context_conflict")
        or context.get("identity_conflict")
        or resolve_result.get("context_conflict")
        or resolve_result.get("identity_conflict")
        or _resolve_has_hard_identity_conflict(resolve_result)
    ):
        return None

    # Keep identifier evidence out of references: the identity probe itself
    # already excludes a title found only in the bibliography, and the DOI must
    # be present in the same native front-matter boundary.
    document_head = (document_identity_text or "")[:_sources.DOCUMENT_IDENTITY_HEAD_CHARS]
    front_matter = _sources._front_matter_before_abstract(document_head)
    if citation_doi not in _doi_values_in_text(front_matter):
        return None

    candidate_ref = dict(ref)
    candidate_ref["title"] = candidate_title
    probe = _sources.document_identity_probe(
        candidate_ref, document_identity_text, None, None
    )
    if not (probe.get("ok") and probe.get("decision") == "confirmed"):
        return None
    probe = dict(probe)
    probe.update({
        "expected_title_source": "doi_anchored_resolved_candidate",
        "reason_code": "identity_confirmed_doi_anchored_resolved_candidate",
        "reason": (
            "citation DOI, resolved DOI, candidate DOI, and native document "
            "front matter confirmed the resolved candidate title"
        ),
        "fallback_confirmation": "doi_anchored_resolved_candidate",
    })
    return probe


def _trusted_springer_jats_front_confirmed(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    identity_extract_text: str | None,
    identity_extract_method: str | None,
    extract_method: str | None,
    method: str,
    decision: str,
) -> bool:
    """Recognize the closed Springer JATS front-matter identity route."""
    context = candidate_context or {}
    identifiers = context.get("identifiers")
    context_doi = _normalise_doi(
        identifiers.get("doi") if isinstance(identifiers, dict) else None
    )
    cited_doi = _normalise_doi(ref.get("doi"))
    resolved_doi = _normalise_doi(resolve_result.get("doi"))
    resolved_identifier = resolve_result.get("resolved_identifier") or {}
    identifier_doi = _normalise_doi(
        resolved_identifier.get("value")
        if isinstance(resolved_identifier, dict)
        and str(resolved_identifier.get("type") or "").lower() == "doi"
        else None
    )
    expected_dois = {doi for doi in (cited_doi, resolved_doi, identifier_doi) if doi}
    if (
        method != "springer_openaccess"
        or extract_method != "api_jats"
        or identity_extract_method != "api_jats_front"
        or context.get("provider") != "springer_openaccess"
        or not isinstance(identity_extract_text, str)
        or not identity_extract_text
        or not context_doi
        or expected_dois != {context_doi}
        or decision != "confirmed"
        or _resolve_has_hard_identity_conflict(resolve_result)
    ):
        return False
    surname = _sources._first_author_surname(ref)
    if surname and not re.search(
        rf"(?<!\w){re.escape(surname)}(?!\w)", identity_extract_text, re.I,
    ):
        return False
    if not re.search(
        rf"(?<![\w/]){re.escape(context_doi)}(?![\w./-])",
        identity_extract_text,
        re.I,
    ):
        return False
    try:
        parsed = urllib.parse.urlsplit(source_ref)
        port = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() == "api.springernature.com"
        and port in (None, 443)
        and parsed.username is None
        and parsed.password is None
        and parsed.path == "/openaccess/jats"
        and not parsed.fragment
        and urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        == {"q": [f"doi:{context_doi}"], "p": ["1"], "s": ["1"]}
    )


def _exact_arxiv_source_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    identity_probe: dict | None = None,
    *,
    user_supplied: bool = False,
) -> str | None:
    """Return the exact arXiv ID only when source URL and expected identity agree.

    The route must be on arxiv.org.  When the downloaded text's identity probe
    is supplied, the route alone is not enough:

    * a text whose head does not contain the cited first author
      (``author_ok is False``) contradicts the citation.  ``author_ok is None``
      (no cited surname / no probe evidence) does not contradict it, but then
      the cited title must be found in the document (``title_position``): the
      route never decides identity alone for a fetched document;
    * a text in which the expected title has no evidence at all in the front
      matter (probe ``reason_code == "front_matter_unreadable"``: title overlap
      below threshold and title not in the head) is another work, e.g. a typo
      arXiv ID pointing to an unrelated paper by a common surname.  A hard
      identifier pointing to another work must not be confirmed by the route.
      The other inconclusive codes (``title_tokens_dispersed``,
      ``short_title_not_isolated``, ``front_matter_author_unreadable``,
      ``no_expected_title_for_front_matter_probe``) all carry some title
      evidence or none expected, so the exact route may still confirm them,
      provided the positive evidence above is present.

    ``identity_probe=None`` is the pre-download candidate selection, where no
    document exists yet.  A document the user supplied certifies its own
    identity: ``user_supplied=True`` keeps the pre-A6 behaviour, the exact ID
    from the route alone (no host or probe refusals).
    """
    if not user_supplied:
        try:
            host = (urllib.parse.urlsplit(str(source_ref or "")).hostname or "").lower()
        except ValueError:
            return None
        if host != "arxiv.org" and not host.endswith(".arxiv.org"):
            return None
        if identity_probe is not None and (
            identity_probe.get("author_ok") is False
            or identity_probe.get("reason_code") == "front_matter_unreadable"
            or not (
                identity_probe.get("author_ok") is True
                or identity_probe.get("title_position") is not None
            )
        ):
            return None
    source_id = _arxiv_id(source_ref)
    if not source_id:
        return None
    identifiers = _candidate_identifiers(candidate_context)
    expected_values = [
        ref.get("doi"), ref.get("url"), ref.get("raw_entry"),
        resolve_result.get("doi"),
    ]
    resolved_identifier = resolve_result.get("resolved_identifier") or {}
    if isinstance(resolved_identifier, dict):
        expected_values.append(resolved_identifier.get("value"))
    resolve_identifiers = resolve_result.get("identifiers") or {}
    if isinstance(resolve_identifiers, dict):
        expected_values.append(resolve_identifiers.get("arxiv_id"))
    for link in resolve_result.get("fulltext_links") or []:
        if not isinstance(link, dict):
            continue
        contexts = [link.get("identity_context")]
        if isinstance(link.get("identity_contexts"), list):
            contexts.extend(link["identity_contexts"])
        for context in contexts:
            if isinstance(context, dict):
                expected_values.append(_candidate_identifiers(context).get("arxiv_id"))
    if source_id in {_arxiv_id(value) for value in expected_values}:
        return source_id

    # An OpenAlex location can identify its arXiv route, but its own arXiv ID
    # is not independent evidence.  It becomes sufficient only when the same
    # candidate DOI agrees exactly with a DOI already present in the citation
    # or Resolve payload/context.
    if (candidate_context or {}).get("provider") != "openalex":
        candidate_values = (identifiers.get("arxiv_id"), identifiers.get("doi"))
        return source_id if source_id in {_arxiv_id(value) for value in candidate_values} else None
    if source_id != _arxiv_id(identifiers.get("arxiv_id")):
        return None
    context_doi = _normalise_doi(identifiers.get("doi"))
    independent_dois = {
        doi for doi in (
            _normalise_doi(ref.get("doi")),
            _normalise_doi(resolve_result.get("doi")),
            _normalise_doi(resolve_identifiers.get("doi"))
            if isinstance(resolve_identifiers, dict) else None,
            _normalise_doi(resolved_identifier.get("value"))
            if isinstance(resolved_identifier, dict) else None,
        ) if doi
    }
    for link in resolve_result.get("fulltext_links") or []:
        if not isinstance(link, dict):
            continue
        contexts = [link.get("identity_context")]
        if isinstance(link.get("identity_contexts"), list):
            contexts.extend(link["identity_contexts"])
        for context in contexts:
            if isinstance(context, dict):
                independent_dois.add(_normalise_doi(_candidate_identifiers(context).get("doi")))
    independent_dois.discard(None)
    return source_id if context_doi and context_doi in independent_dois else None


def _exact_acl_source_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
) -> str | None:
    parsed = parse_url(source_ref)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    if host not in {"aclanthology.org", "aclweb.org"}:
        return None
    source_id = _acl_id(source_ref)
    if not source_id:
        return None
    identifiers = _candidate_identifiers(candidate_context)
    values = [
        ref.get("doi"), ref.get("url"), resolve_result.get("doi"),
        (
            candidate_context.get("provider_record_id")
            if isinstance(candidate_context, dict)
            else None
        ),
        identifiers.get("doi"), identifiers.get("provider_record_id"),
        identifiers.get("acl_id"), resolve_result.get("paper_id"),
        (resolve_result.get("resolved_identifier") or {}).get("value")
        if isinstance(resolve_result.get("resolved_identifier"), dict) else None,
    ]
    expected = {_acl_id(value) for value in values if _acl_id(value)}
    return source_id if source_id in expected else None


def _ascii_letters(text: str) -> str:
    folded = unicodedata.normalize("NFKD", str(text).lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in folded if not unicodedata.combining(c)))


def _given_plus_surname_forms(ref: dict, surname: str) -> frozenset[str]:
    """Owner tokens made of the cited first author's given name or initial and surname."""
    raw = re.sub(r"[{}\\]", "", str(ref.get("raw_entry") or ""))
    title = str(ref.get("title") or "").strip()
    if title:
        match = re.search(re.sub(r"\\\s+", r"\\s+", re.escape(title)), raw, re.IGNORECASE)
        if match and match.start() > 0:
            raw = raw[:match.start()]
    author = re.split(r"\s+(?:and|&)\s+|;|\bet al\b", raw, maxsplit=1)[0]
    parts = [part for part in author.split(",") if part.strip()]
    # "Surname, Given" names the given name after the first comma; otherwise it
    # shares the segment with the surname ("Given Surname", "Surname G").
    if len(parts) > 1 and _ascii_letters(parts[0]) == surname:
        author = parts[1]
    else:
        author = parts[0] if parts else ""
    given = [
        _ascii_letters(word) for word in re.findall(r"[^\W\d_]+", author)[:4]
        if _ascii_letters(word) and _ascii_letters(word) != surname
    ]
    forms = set()
    for word in given:
        forms.update({f"{word}{surname}", f"{word[0]}{surname}"})
    return frozenset(forms)


def _personal_site_labels(parsed: urllib.parse.ParseResult) -> frozenset[str]:
    """The leftmost host label and the ``~user`` path segments, letters and digits only.

    Only these can own a given name or initial + a short surname: "kaiminghe",
    "~ang".  "the" in "/papers/the-annual-report.pdf" is a word, not He T's name.
    """
    labels = {(parsed.hostname or "").split(".")[0]}
    labels.update(
        segment[1:] for segment in urllib.parse.unquote(parsed.path).split("/")
        if segment.startswith("~")
    )
    return frozenset(_ascii_letters(label) for label in labels) - {""}


def _exact_author_copy_identity(
    ref: dict,
    resolve_result: dict,
    candidate_context: dict | None,
    source_ref: str,
    text: str,
) -> bool:
    """Conservative author-copy fallback for titles split by PDF layout.

    It requires an exact per-candidate DOI, an author-owned hostname/path, the
    cited surname in the front matter, and near-complete unordered title tokens.
    """
    identifiers = _candidate_identifiers(candidate_context)
    context_doi = _normalise_doi(identifiers.get("doi"))
    expected_dois = {
        doi for doi in (
            _normalise_doi(ref.get("doi")),
            _normalise_doi(resolve_result.get("doi")),
        ) if doi
    }
    resolved_identifier = resolve_result.get("resolved_identifier") or {}
    if isinstance(resolved_identifier, dict):
        expected_doi = _normalise_doi(resolved_identifier.get("value"))
        if expected_doi:
            expected_dois.add(expected_doi)
    surname = _sources._first_author_surname(ref)
    parsed = parse_url(source_ref)
    owner_tokens = [
        token for token in re.split(r"[^a-z0-9]+", f"{parsed.netloc}{parsed.path}".lower())
        if token
    ]
    normalized_surname = re.sub(r"[^a-z0-9]", "", (surname or "").lower())
    head = unicodedata.normalize(
        "NFKC", (text or "")[:_sources.DOCUMENT_IDENTITY_HEAD_CHARS]
    )
    expected_title = (
        str((candidate_context or {}).get("title") or "").strip()
        or str(ref.get("title") or "").strip()
        or str(resolve_result.get("matched_title") or "").strip()
    )
    cited_title = str(ref.get("title") or resolve_result.get("matched_title") or "").strip()
    expected_title = unicodedata.normalize("NFKC", expected_title)
    cited_title = unicodedata.normalize("NFKC", cited_title)
    if not context_doi or context_doi not in expected_dois:
        return False
    # Ownership is the surname as a whole host/path token, or (for 4+ letters,
    # e.g. ``gandhilab.org``, ``~lecun``) inside one token; "li" in "publications"
    # or "he" in "the" is not ownership.  A shorter surname also owns a token that
    # is exactly given name or initial + surname (``kaiminghe.github.io``, ``~ang``).
    short_forms = (
        _given_plus_surname_forms(ref, normalized_surname)
        if 0 < len(normalized_surname) < 4 else frozenset()
    )
    if not normalized_surname or not (
        any(
            token == normalized_surname
            or (len(normalized_surname) >= 4 and normalized_surname in token)
            for token in owner_tokens
        )
        or bool(short_forms & _personal_site_labels(parsed))
    ):
        return False
    if not surname or not _surname_phrase_in_text(
        _sources._identity_comparison_phrase(surname), head,
    ):
        return False
    if cited_title and expected_title:
        cited_tokens = _sources._tokens(cited_title)
        candidate_tokens = _sources._tokens(expected_title)
        fidelity = len(cited_tokens & candidate_tokens) / max(len(cited_tokens), 1)
        if fidelity < 0.8:
            return False
    expected_tokens = _sources._tokens(expected_title)
    if len(expected_tokens) < 3:
        return False
    overlap = len(expected_tokens & _sources._tokens(head)) / len(expected_tokens)
    return overlap >= 0.9
