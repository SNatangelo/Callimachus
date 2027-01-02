#!/usr/bin/env python3
# core/parse/reference_links.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference recovery and URL attachment from the PDF link layer (moved verbatim from parse_manuscript)."""

import re
import urllib.parse

try:
    from core.parse.parsing_common import _make_reference
except ImportError:  # direct file execution
    from parsing_common import _make_reference


_PRINTED_LABEL_RE = re.compile(r"^\s*(?:\[\s*(\d{1,4})\s*\]|\(?(\d{1,4})[.)])\s")
_ANCHOR_NUMBER_RE = re.compile(r"(\d+)\D*$")


def _refuse(link_layer, reason: str) -> list[dict]:
    link_layer.recovery_refusal = reason
    return []


def _refs_from_link_layer(link_layer) -> list[dict]:
    """Rebuild a reference list from the PDF hyperlink layer's anchors.

    The last-resort recovery when reference parsing collapses (see the call site
    in parse()).  Only anchors that carry entry text are kept.  An entry is
    numbered by the label printed in its own text; without labels it is numbered
    by position, which is only sound when position proves the order and every
    entry has its anchor.  Anything else is refused (the earlier result stands)
    and the reason is recorded on the layer, never papered over by renumbering.
    """
    entries = [r for r in link_layer.references.values() if (r.text or "").strip()]
    if not entries:
        return []
    labels = [_PRINTED_LABEL_RE.match(r.text) for r in entries]
    if all(labels):
        numbers = [int(m.group(1) or m.group(2)) for m in labels]
        ordered = sorted(zip(numbers, entries), key=lambda pair: pair[0])
        wanted = list(range(ordered[0][0], ordered[0][0] + len(ordered)))
        if [n for n, _r in ordered] != wanted or ordered[0][0] != 1:
            return _refuse(link_layer, "printed entry numbers are not 1..n: an entry has no anchor")
        return [_make_reference(n, r.text.strip()) for n, r in ordered]
    if any(labels):
        return _refuse(link_layer, "only some entries carry a printed number")
    if len({r.col for r in entries}) > 1:
        return _refuse(link_layer, "several columns without printed numbers: column order not established")
    ordered_entries = sorted(entries, key=lambda r: (r.page, r.y))
    anchor_numbers = [_ANCHOR_NUMBER_RE.search(r.name) for r in ordered_entries]
    if all(anchor_numbers):
        values = sorted(int(m.group(1)) for m in anchor_numbers)
        if values != list(range(values[0], values[0] + len(values))):
            return _refuse(link_layer, "anchor numbers skip an entry: an entry has no anchor")
    return [_make_reference(n, r.text.strip()) for n, r in enumerate(ordered_entries, 1)]


_DOI_RESOLVER_HOSTS = frozenset({
    "doi.org", "www.doi.org", "dx.doi.org", "www.dx.doi.org",
})
_ANNOTATION_DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.IGNORECASE)


def _annotation_doi_url(url: object) -> str | None:
    """Return a DOI only from a canonical HTTP(S) DOI-resolver annotation."""
    if not isinstance(url, str):
        return None
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if (parsed.hostname or "").casefold() not in _DOI_RESOLVER_HOSTS:
        return None
    doi = urllib.parse.unquote(parsed.path.lstrip("/")).strip().rstrip(".,;>")
    return doi if _ANNOTATION_DOI_RE.fullmatch(doi) else None


_DOI_CUT_CHARS = "-./("


def _squash(text: object) -> str:
    return re.sub(r"\s+", "", str(text or "")).casefold()


def _doi_is_cut(ref: dict, cited_doi: str, annotation_doi: str) -> bool:
    """Whether the entry's own DOI visibly stops short: it ends on a character a DOI
    cannot end on, or on a line break (or the end of the entry) with the rest of the
    longer DOI printed right after it."""
    if cited_doi[-1] in _DOI_CUT_CHARS:
        return True
    raw = str(ref.get("raw_entry") or "")
    at = raw.casefold().rfind(cited_doi.casefold())
    if at < 0:
        return False
    following = raw[at + len(cited_doi):]
    rest = _squash(following)
    tail = _squash(annotation_doi[len(cited_doi):])
    return not rest or following.lstrip(" \t").startswith("\n") or rest.startswith(tail)


def _complete_truncated_dois(references: list[dict], links: list[dict] | None) -> None:
    """Replace an entry's truncated DOI by the longer DOI of one DOI-resolver annotation.

    All of these must hold, otherwise the entry keeps its own DOI: the entry's DOI
    is visibly cut (see ``_doi_is_cut``); the annotation's visible text lies inside
    that entry's text; the longer DOI is not the visible DOI of another entry (a
    work and its update, ``CD004407`` / ``CD004407.pub2``, are two works); and the
    completion is unique both ways.
    """
    squashed_entries = [_squash(ref.get("raw_entry")) for ref in references]
    other_dois = [str(ref.get("doi") or "").strip().casefold() for ref in references]
    doi_completions: dict[int, list[tuple[dict, str]]] = {}
    completed_by: dict[str, set[int]] = {}
    for ref_index, ref in enumerate(references):
        cited_doi = str(ref.get("doi") or "").strip()
        if not cited_doi:
            continue
        candidates: list[tuple[dict, str]] = []
        for link in links or []:
            if not isinstance(link, dict):
                continue
            annotation_doi = _annotation_doi_url(link.get("url"))
            # PyMuPDF can expose phantom spaces inside the glyph run covered by
            # one annotation (``do i.o r g/...03. 032``).  Removing whitespace
            # only for these corroboration checks preserves the requirement that
            # the cited prefix is visibly present under the DOI link.
            visible_doi_text = _squash(link.get("text"))
            if not (
                annotation_doi is not None
                and annotation_doi.casefold() != cited_doi.casefold()
                and annotation_doi.casefold().startswith(cited_doi.casefold())
                and cited_doi.casefold() in visible_doi_text
                and _doi_is_cut(ref, cited_doi, annotation_doi)
                and visible_doi_text in squashed_entries[ref_index]
            ):
                continue
            longer = annotation_doi.casefold()
            if any(
                other_dois[index] == longer or _squash(longer) in squashed_entries[index]
                for index in range(len(references)) if index != ref_index
            ):
                continue
            candidates.append((link, annotation_doi))
            completed_by.setdefault(longer, set()).add(ref_index)
        if candidates:
            doi_completions[ref_index] = candidates

    for ref_index, candidates in doi_completions.items():
        if len(candidates) != 1:
            continue
        link, completed_doi = candidates[0]
        if len(completed_by[completed_doi.casefold()]) != 1:
            continue
        existing_url = references[ref_index].get("url")
        existing_doi = _annotation_doi_url(existing_url)
        cited_doi = str(references[ref_index].get("doi") or "").strip()
        if existing_url and (existing_doi is None or existing_doi.casefold() != cited_doi.casefold()):
            continue
        references[ref_index]["doi"] = completed_doi
        references[ref_index]["url"] = str(link["url"]).strip()
        references[ref_index]["url_discovered_via"] = "pdf_annotation_doi_prefix"


def _attach_external_reference_urls(references: list[dict], links: list[dict] | None) -> None:
    """Attach PDF URLs through unique DOI completion, URL anchors or exact titles.

    DOI completion requires the parsed DOI as a visible strict prefix of one
    unique DOI-resolver annotation.  A visible URL annotation must occur once
    in one raw reference entry; a parsed URL is replaced only when it is a
    literal prefix of that annotation's embedded target and the visible label
    continues after a whitespace break.  The title route deliberately avoids
    fuzzy matching because external annotations also occur throughout
    manuscript prose and could otherwise be assigned to an unrelated entry.
    """
    _complete_truncated_dois(references, links)

    visible_url_candidates: dict[int, list[tuple[dict, str]]] = {}
    for link in links or []:
        if not isinstance(link, dict):
            continue
        visible_text = str(link.get("text") or "").strip()
        if not re.match(r"^https?:\s*//", visible_text, re.IGNORECASE):
            continue
        embedded_url = str(link.get("url") or "").strip()
        if not embedded_url:
            continue

        matching_refs = []
        for ref_index, ref in enumerate(references):
            raw_entry = str(ref.get("raw_entry") or "")
            occurrences = raw_entry.count(visible_text)
            if occurrences:
                matching_refs.append((ref_index, occurrences))
        if len(matching_refs) != 1 or matching_refs[0][1] != 1:
            continue

        ref_index = matching_refs[0][0]
        visible_url_candidates.setdefault(ref_index, []).append((link, embedded_url))

    refs_by_embedded_url: dict[str, set[int]] = {}
    for ref_index, candidates in visible_url_candidates.items():
        for _link, embedded_url in candidates:
            refs_by_embedded_url.setdefault(embedded_url, set()).add(ref_index)

    for ref_index, candidates in visible_url_candidates.items():
        if len(candidates) != 1:
            continue
        link, embedded_url = candidates[0]
        if len(refs_by_embedded_url[embedded_url]) != 1:
            continue

        existing_url = str(references[ref_index].get("url") or "").strip()
        if existing_url:
            visible_text = str(link.get("text") or "").strip()
            visible_tail = visible_text[len(existing_url):] if visible_text.startswith(existing_url) else ""
            if (
                references[ref_index].get("url_discovered_via")
                or embedded_url == existing_url
                or not embedded_url.startswith(existing_url)
                or len(embedded_url) <= len(existing_url)
                or not visible_tail
                or not visible_tail[0].isspace()
                or not visible_tail.strip()
                or not re.match(r"[A-Za-z0-9]", visible_tail.lstrip())
            ):
                continue
        references[ref_index]["url"] = embedded_url
        references[ref_index]["url_discovered_via"] = "pdf_annotation_visible_url"

    by_title: dict[str, list[dict]] = {}
    for ref in references:
        key = " ".join(re.findall(r"[a-z0-9]+", str(ref.get("title") or "").lower()))
        if key:
            by_title.setdefault(key, []).append(ref)
    for link in links or []:
        if not isinstance(link, dict):
            continue
        url = str(link.get("url") or "").strip()
        key = " ".join(re.findall(r"[a-z0-9]+", str(link.get("text") or "").lower()))
        matches = by_title.get(key) or []
        if len(matches) == 1 and url and not matches[0].get("url"):
            matches[0]["url"] = url
            matches[0]["url_discovered_via"] = "pdf_annotation_exact_title"


def _unique_front_matter_doi(title_evidence: object) -> str | None:
    """Return the sole declared manuscript DOI, never a bibliography DOI."""
    if not isinstance(title_evidence, dict):
        return None
    identifiers = title_evidence.get("identifiers")
    if not isinstance(identifiers, (list, tuple)):
        return None

    values = set()
    found = False
    doi_re = re.compile(r"10\.\d{4,9}/[-._;()/:A-Z0-9]+\Z", re.IGNORECASE)
    for item in identifiers:
        if (
            not isinstance(item, dict)
            or item.get("scheme") != "doi"
            or item.get("source") != "front_matter_text"
        ):
            continue
        found = True
        value = item.get("value")
        if not isinstance(value, str):
            return None
        normalized = value.strip().rstrip(".,;:)]}").casefold()
        if not doi_re.fullmatch(normalized):
            return None
        values.add(normalized)
    return next(iter(values)) if found and len(values) == 1 else None


def _link_layer_summary(link_layer) -> dict | None:
    """What the parse record says about the PDF link layer."""
    if not link_layer:
        return None
    return {
        "references": len(link_layer.references),
        "citations": len(link_layer.citations),
        "resolved": len(link_layer.resolved()),
        "recovery_refusal": link_layer.recovery_refusal,
    }
