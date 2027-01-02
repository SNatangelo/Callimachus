# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref title normalisation, equivalence and title-based match profiles."""
from __future__ import annotations

from difflib import SequenceMatcher
import html
import re
import unicodedata

from . import candidates as _crossref_candidates
from ... import matching as _matching
from ... import sources as _sources
from ...evidence.title_records import normalize_title_aliases
from .proofs import (
    _crossref_doi_key,
)


_SELECTED_CROSSREF_TITLE_CONTEXT_FIELDS = (
    "author",
    "published-print",
    "published-online",
    "published",
    "issued",
    "created",
    "type",
    "container-title",
)


_COMPACT_TEX_COMMANDS = (
    "emph",
    "mathit",
    "mathbf",
    "mathrm",
    "textit",
    "textrm",
)


def _compact_citation_title(value: object) -> str | None:
    """Return a closed exact-comparison form for citation-owned titles.

    This is deliberately not a similarity measure: it admits only typography
    differences internal to a title word, such as hyphens and TeX subscript
    markup.  Other punctuation remains a word boundary.  A missing citation
    title never obtains this route.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    compact = unicodedata.normalize("NFKC", value).casefold()
    for command in _COMPACT_TEX_COMMANDS:
        compact = re.sub(
            rf"\\{command}\s*\{{([^{{}}]*)\}}", r"\1", compact,
        )
    compact = re.sub(r"\$\s*_\s*\{?([\w]+)\}?\s*\$", r"_\1", compact)
    compact = re.sub(r"_\s*\{([\w]+)\}", r"_\1", compact)
    compact = compact.replace(r"\_", "_")
    compact = re.sub(r"(?<=\w)[\-‐‑‒–—―](?=\w)", "", compact)
    compact = re.sub(r"(?<=\w)_(?=\w)", "", compact)
    compact = " ".join(re.sub(r"[\W_]+", " ", compact).split())
    return compact or None


def _titles_exactly_equivalent(cited_title: object, matched_title: object) -> bool:
    """Whether two explicit titles differ only in closed typography differences."""
    cited = _compact_citation_title(cited_title)
    matched = _compact_citation_title(matched_title)
    if cited is not None and matched is not None and cited == matched:
        return True
    if not isinstance(matched_title, str):
        return False
    unescaped = html.unescape(matched_title)
    if unescaped == matched_title:
        return False
    # Crossref may preserve escaped presentational wrappers in the title field.
    # Remove only paired outer tags from this closed comparison representation;
    # the original matched_title remains untouched in resolver provenance.
    wrapper = re.fullmatch(
        r"\s*<([A-Za-z][\w:-]*)(?:\s+[^<>]*)?>\s*(.*?)\s*</\1>\s*",
        unescaped,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if wrapper is None:
        return False
    matched = _compact_citation_title(wrapper.group(2))
    return cited is not None and matched is not None and cited == matched


def _citation_title_exactly_equivalent(ref: dict, matched_title: object) -> bool:
    """Whether an explicit citation title and Crossref title differ only in typography."""
    return _titles_exactly_equivalent(ref.get("title"), matched_title)


def _crossref_candidate_title_equivalent(
    ref: dict, msg: dict, profile: dict,
) -> bool:
    """Check exact title equivalence against this Crossref record's safe titles."""
    complete_title = _crossref_complete_title(msg)
    if _citation_title_exactly_equivalent(ref, complete_title):
        return True
    if (
        profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
        or _crossref_has_conflicting_cited_subtitle(ref, msg)
    ):
        return False

    record_doi = _crossref_doi_key(msg.get("DOI"))
    cited_doi = _crossref_doi_key(ref.get("doi"))
    if not record_doi or (cited_doi and cited_doi != record_doi):
        return False

    from core.resolve import service as resolve_mod

    for alias in _crossref_attested_title_aliases(msg):
        if (
            _crossref_doi_key(alias.get("provider_record_id")) != record_doi
            or _crossref_doi_key(
                (alias.get("identifier") or {}).get("value"),
            ) != record_doi
            or not _citation_title_exactly_equivalent(ref, alias.get("title"))
        ):
            continue
        alias_profile = resolve_mod._metadata_match_profile(
            ref, msg, alias["title"],
        )
        if (
            alias_profile.get("ordinal_conflict") is not True
            and alias_profile.get("metadata_conflict") is not True
        ):
            return True
    return False


def _crossref_primary_title(msg: object) -> str | None:
    """Return the primary Crossref title when its shape is usable."""
    if not isinstance(msg, dict):
        return None
    titles = msg.get("title")
    if (
        not isinstance(titles, list)
        or not titles
        or not isinstance(titles[0], str)
        or not titles[0].strip()
    ):
        return None
    return titles[0].strip()


def _crossref_complete_title(msg: object) -> str | None:
    """Return a Crossref work title with its optional subtitle composed once."""
    title = _crossref_primary_title(msg)
    if title is None:
        return None
    subtitles = msg.get("subtitle")
    if not isinstance(subtitles, list) or not subtitles or not isinstance(subtitles[0], str):
        return title
    subtitle = subtitles[0].strip()
    if not subtitle:
        return title

    normalized_title = _compact_citation_title(title)
    normalized_subtitle = _compact_citation_title(subtitle)
    if normalized_title and normalized_subtitle and (
        normalized_title == normalized_subtitle
        or f" {normalized_subtitle} " in f" {normalized_title} "
    ):
        return title
    return f"{title}: {subtitle}"


def _crossref_attested_title_aliases(msg: object) -> list[dict]:
    """Project actual Crossref title arrays with their native field positions."""
    if not isinstance(msg, dict):
        return []
    record_id = _crossref_doi_key(msg.get("DOI"))
    if not record_id:
        return []
    canonical = _crossref_complete_title(msg)
    raw_rows: list[dict] = []
    for field in ("title", "original-title", "short-title"):
        values = msg.get(field)
        if not isinstance(values, list):
            continue
        for index, value in enumerate(values):
            if not isinstance(value, str) or not value.strip():
                continue
            # Only Crossref's existing primary-title composition is established.
            # Do not create a primary/alternate × subtitle cross product.
            title = (
                _crossref_complete_title(msg)
                if field == "title" and index == 0 else value.strip()
            )
            if canonical and _titles_exactly_equivalent(canonical, title):
                continue
            raw_rows.append({
                "title": title,
                "provider": "crossref",
                "provider_record_id": record_id,
                "identifier": {"scheme": "doi", "value": record_id},
                "source_field": f"{field}[{index}]",
            })
    return normalize_title_aliases(raw_rows)


def _literal_crossref_doi_echo(msg: object, requested_doi: object) -> str | None:
    if not isinstance(msg, dict):
        return None
    returned = msg.get("DOI")
    requested = _crossref_doi_key(requested_doi)
    if (
        not isinstance(returned, str) or not requested
        or returned.strip().casefold() != requested.casefold()
    ):
        return None
    return returned.strip()


def _selected_crossref_title_context(
    msg: object, *, requested_doi: object,
) -> dict | None:
    """Keep only native scoring metadata for the exact Crossref DOI record."""
    record_id = _literal_crossref_doi_echo(msg, requested_doi)
    if record_id is None:
        return None
    scoring_message = {
        field: msg[field]
        for field in _SELECTED_CROSSREF_TITLE_CONTEXT_FIELDS
        if field in msg
    }
    return {
        "provider": "crossref",
        "record_id": record_id,
        "scoring_message": scoring_message,
        "primary_title": _crossref_primary_title(msg),
        **({"relations": msg["relation"]} if msg.get("relation") else {}),
        # The registered book's own publisher and ISBNs: the proof that a
        # chapter cited with this DOI belongs to this book (never scored).
        **({"publisher": msg["publisher"]} if isinstance(msg.get("publisher"), str) else {}),
        **({"isbn": msg["ISBN"]} if isinstance(msg.get("ISBN"), list) else {}),
    }


def _attach_crossref_title_aliases(
    result: dict, msg: object, *, requested_doi: object | None = None,
) -> dict:
    aliases = _crossref_attested_title_aliases(msg)
    if not aliases:
        return result
    if requested_doi is not None and _literal_crossref_doi_echo(msg, requested_doi) is None:
        return result
    result["matched_title_aliases"] = aliases
    return result


def _crossref_primary_title_match_profile(ref: dict, msg: dict) -> dict | None:
    """Return primary-title evidence only for an exact, independently corroborated citation."""
    from core.resolve import service as resolve_mod

    primary_title = _crossref_primary_title(msg)
    if (
        primary_title is None
        or _crossref_complete_title(msg) == primary_title
        or not _citation_title_exactly_equivalent(ref, primary_title)
    ):
        return None

    primary_profile = resolve_mod._metadata_match_profile(ref, msg, primary_title)
    comparisons = {
        item.get("kind"): item
        for item in primary_profile.get("coordinate_comparisons") or ()
        if isinstance(item, dict)
    }
    has_exact_article_identity = (
        comparisons.get("container", {}).get("status") == "match"
        and comparisons.get("volume", {}).get("status") == "match"
        and any(
            comparisons.get(kind, {}).get("status") == "match"
            for kind in ("article_page_range", "article_number")
        )
    )
    if (
        primary_profile.get("author_match") is True
        and primary_profile.get("year_match") is True
        and has_exact_article_identity
    ):
        return primary_profile
    return None


def _unsupported_title_fragment(
    ref: dict, msg: dict, profile: dict,
) -> bool:
    """Identify a Crossref title fragment that no author, year or coordinate supports.

    Candidate-token coverage is directional. A short candidate title can score
    as a full match merely because its words occur throughout a longer cited
    title, so require independent identity support before admitting that shape.
    """
    from core.resolve import service as resolve_mod

    candidate_title = _crossref_complete_title(msg)
    cited_title = ref.get("title")
    if (
        not isinstance(cited_title, str)
        or not isinstance(candidate_title, str)
        or _citation_title_exactly_equivalent(ref, candidate_title)
        or _crossref_primary_title_match_profile(ref, msg) is not None
    ):
        return False

    cited_tokens = _matching.titles._title_key(cited_title).split()
    candidate_tokens = _matching.titles._title_key(candidate_title).split()
    min_tokens = getattr(resolve_mod, "TITLE_MIN_TOKENS", 3)
    if (
        len(cited_tokens) < min_tokens
        or len(candidate_tokens) < min_tokens
        or len(candidate_tokens) >= len(cited_tokens)
        or not set(candidate_tokens).issubset(set(cited_tokens))
    ):
        return False

    overlap = profile.get("title_overlap")
    if not isinstance(overlap, (int, float)) or overlap < 0.85:
        return False
    if profile.get("author_match") is True:
        return False

    try:
        same_year = int(ref.get("year")) == int(profile.get("matched_year"))
    except (TypeError, ValueError):
        same_year = None  # an unsaid year supports nothing
    if same_year or same_year is False and (
        profile.get("year_match") is not False or profile.get("year_mismatch_plausible") is True
    ):
        return False

    coordinate_matches = {
        "volume", "issue", "article_page_range", "article_locator",
        "elocator", "article_number",
    }
    if any(
        isinstance(item, dict)
        and item.get("kind") in coordinate_matches
        and item.get("status") == "match"
        for item in profile.get("coordinate_comparisons") or ()
    ):
        return False
    return True


def _crossref_has_conflicting_cited_subtitle(ref: dict, msg: dict) -> bool:
    """Reject an optional Crossref subtitle that conflicts with explicit cited title text."""
    complete_title = _crossref_complete_title(msg)
    cited_title_key = _compact_citation_title(ref.get("title"))
    subtitles = msg.get("subtitle") if isinstance(msg, dict) else None
    subtitle = subtitles[0] if isinstance(subtitles, list) and subtitles else None
    if (
        not cited_title_key
        or not isinstance(subtitle, str)
        or not subtitle.strip()
        or complete_title is None
        or complete_title == _crossref_primary_title(msg)
    ):
        return False
    subtitle_tokens = _sources._tokens(subtitle)
    if not subtitle_tokens:
        return False

    # The Crossref subtitle composes with its primary title only. For aliases
    # from other native title arrays, use the subtitle only as a conflict check;
    # never manufacture alternate-title/subtitle combinations.
    prefixes: list[str] = []
    primary = _crossref_primary_title(msg)
    if primary:
        prefixes.append(primary)
    for field in ("title", "original-title", "short-title"):
        values = msg.get(field)
        if not isinstance(values, list):
            continue
        for index, value in enumerate(values):
            if not isinstance(value, str) or not value.strip():
                continue
            candidate = (
                complete_title
                if field == "title" and index == 0 else value.strip()
            )
            if candidate and candidate not in prefixes:
                prefixes.append(candidate)

    def token_coverage(source: set[str], target: set[str]) -> float:
        return sum(
            any(SequenceMatcher(None, token, other).ratio() >= 0.85 for other in target)
            for token in source
        ) / len(source)

    for prefix in prefixes:
        prefix_key = _compact_citation_title(prefix)
        if (
            not prefix_key
            or _citation_title_exactly_equivalent(ref, prefix)
            or _citation_title_exactly_equivalent(ref, complete_title)
            or not cited_title_key.startswith(f"{prefix_key} ")
        ):
            continue
        cited_suffix_tokens = _sources._tokens(
            cited_title_key[len(prefix_key):]
        )
        if not cited_suffix_tokens:
            continue
        if min(
            token_coverage(cited_suffix_tokens, subtitle_tokens),
            token_coverage(subtitle_tokens, cited_suffix_tokens),
        ) < 0.85:
            return True
    return False


def _candidate_dedupe_key(msg: dict) -> tuple[str, object]:
    return _crossref_candidates.candidate_dedupe_key(
        msg,
        complete_title=_crossref_complete_title,
        compact_title=_compact_citation_title,
    )
