# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Plain-text helpers and DOI normalisation for the source summary HTML."""
from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any
from urllib.parse import quote, unquote, urlsplit
import re


def _fetch_text_state(tier: Any, pending_task: bool, availability: Any) -> str:
    """Classify one source's Fetch outcome; unknown data never reads as success."""
    tier = str(tier or "").casefold()
    if tier == "fulltext":
        return "fulltext"
    if pending_task:
        return "to_provide"
    if tier == "abstract":
        return "abstract"
    if str(availability or "").casefold() == "absent":
        return "none"
    return "queued"


_ET_AL_NEXT = re.compile(r"\s*[,;]?\s*(?:(?:and|&)\s+)?et\s+al\b", re.IGNORECASE)


def cited_authors_text(parsed: Mapping[str, Any], shown: str) -> str:
    """Return the author names to show, ending in "et al." when the reference does.

    ``shown`` holds the names already read as ``authors``; when there are none, the
    names printed before "et al." are used. For display alone: no field is changed.
    """
    from core.parse.reference_readers import validate_parse
    from core.resolve.biblio_values import _cited_leading_authors

    raw_entry = parsed.get("raw_entry") or parsed.get("normalized_raw_entry")
    if not shown:
        names = _cited_leading_authors({**parsed, "raw_entry": raw_entry})
        return "; ".join((*names, "et al.")) if names else ""
    proof = parsed.get("bibliographic_parse")
    if (not isinstance(proof, Mapping) or proof.get("conflicts") or not isinstance(raw_entry, str)
            or not validate_parse(proof, raw_entry)):
        return shown
    authors = proof["fields"].get("authors")
    if not authors or authors["value"] != parsed.get("authors"):
        return shown
    open_list = _ET_AL_NEXT.match(raw_entry, max(span["end"] for span in authors["spans"]))
    return f"{shown}; et al." if open_list else shown


def _best_source_label(best_source: Mapping[str, Any]) -> str:
    """Return the recorded origin of the best source, only from stored data."""
    label = best_source.get("url")
    if not label and str(best_source.get("source_ref") or "").startswith(("https://", "http://")):
        label = best_source["source_ref"]
    if not label and best_source.get("path"):
        label = str(best_source["path"]).replace("\\", "/").rsplit("/", 1)[-1]
    return str(label).strip() if label else ""


def _source_evidence_html(item: Any) -> str:
    """Reflow recorded evidence for display without changing its stored text."""
    raw = str(item).replace("\r\n", "\n").replace("\r", "\n").strip()
    paragraphs = []
    for paragraph in re.split(r"\n[ \t]*\n+", raw):
        lines = []
        for physical_line in paragraph.split("\n"):
            physical_line = physical_line.strip()
            if not physical_line:
                continue
            if not lines or re.match(r"(?:[-*+•]|\d+[.)])[ \t]+", physical_line):
                lines.append(physical_line)
            else:
                # Keep a printed hyphen; do not guess whether it belongs to a word.
                joiner = "" if re.search(r"\w-$", lines[-1]) else " "
                lines[-1] += joiner + physical_line
        paragraphs.append("<br>".join(escape(line) for line in lines))
    return "<br><br>".join(paragraphs)


def _source_summary_title(row: Mapping[str, Any], text: Mapping[str, str]) -> str:
    """Return the user-facing source title as plain text for native widgets."""
    from core.app.guided_fetch import source_display_title

    details = row.get("details") if isinstance(row.get("details"), Mapping) else {}
    parsed = details.get("parsed") if isinstance(details.get("parsed"), Mapping) else {}
    has_citation_fields = any(
        key in parsed for key in ("title", "raw_entry", "normalized_raw_entry")
    )
    title = (
        source_display_title(parsed, ref_number=row.get("ref_number"))
        if has_citation_fields
        else row.get("title")
    )
    return str(title).strip() if title not in (None, "") else text["summary_not_recorded"]


def _normalized_doi(value: Any) -> str | None:
    if type(value) is not str:
        return None
    doi = value.strip()
    doi = re.sub(r"(?i)^https?://(?:dx\.)?doi\.org/", "", doi)
    doi = re.sub(r"(?i)^doi:\s*", "", doi).strip()
    if (not re.fullmatch(r"10\.\d{4,9}/[A-Za-z0-9._;()/+:-]+", doi)
            or any(ord(char) < 33 for char in doi)):
        return None
    return doi.casefold()


def _registered_doi_url(value: str) -> str | None:
    if not value.startswith("https://doi.org/"):
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.netloc != "doi.org" or parsed.query or parsed.fragment:
        return None
    doi = _normalized_doi(unquote(parsed.path[1:]))
    canonical = f"https://doi.org/{quote(doi, safe='/().;:+-_')}" if doi else None
    return canonical if canonical == value else None
