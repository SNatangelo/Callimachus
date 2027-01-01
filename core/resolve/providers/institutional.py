#!/usr/bin/env python3
# core/resolve/providers/institutional.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Institutional / grey-literature report resolver.

A citation to an institutional report — WHO, FDA, EMA, a national agency, an
inter-governmental body — is a hard case for the scholarly resolvers: the report
itself is almost never in Crossref / OpenAlex / Europe PMC (only *derivative*
articles *about* it are, which the author-conflict guard now correctly rejects),
and the citation frequently carries no DOI and no link. The document actually
lives on the institution's own site (who.int, fda.gov, europa.eu, ...).

This resolver recovers it the only way that works: a plain web search of the
title, then a strict discriminator that accepts a result as the report ONLY when

  1. the result's host is authoritative *by class* — an authoritative TLD
     (.gov/.int/.edu/.mil, incl. multi-label like gov.uk) or a configured
     inter-governmental domain — NOT a hardcoded institution name;
  2. it is *institution-coherent*: an identity token taken FROM THE CITATION's
     own organisational author (its acronym or a significant name word) appears
     in the result host or title. We never write "who.int" in code — we match
     the citation's own token against the result;
  3. it is *title-coherent*: all significant cited-title words recur in the
     result title; institution suffixes and other added words are allowed.
  4. if the citation supplies a publication year, the provider title or URL path
     explicitly identifies that same year.

Domain classes, organisational-author words, and report-like words live in
``config/institutional_sources.json``. Complete title wording and year agreement
are fixed fail-closed admission constraints.

Honesty: a report recovered here is the primary document, but its identity was
established by web search of a non-scholarly, link-less citation — not by a
strong identifier or a scholarly index. The result is therefore marked
``resolution_basis="institutional_web"`` with medium existence confidence, and it
carries ``identity_basis="web_search"`` so the fetch stage stores the text as
``externally_corroborated_text`` (capped reliability — never a fully-green claim).
"""

from __future__ import annotations

import functools
import json
import os
import re
import urllib.parse

from core.search.keys import web_search_configured
from ..word_lists import word_list

NAME = "institutional_search"
RESOLVE_NAME = "institutional_search"
MANIFEST = {"origin": "websearch"}
# Invoked only through a dedicated last-resort gate in core.resolve (never adopted
# by the optional metadata stage), so an institutional web copy can add a
# resolution but never displace an authoritative index match.
OPTIONAL_STAGE = False

_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config", "institutional_sources.json")

# Words that never carry organisational identity (skipped when deriving an acronym
# or matching significant name words for coherence).
_NAME_STOPWORDS = frozenset(word_list("venue_words", "small_words_in_institution_names"))

@functools.lru_cache(maxsize=1)
def _config() -> dict:
    try:
        with open(_CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


# --------------------------------------------------------------------------- #
#  Citation-side detection                                                     #
# --------------------------------------------------------------------------- #

def _author_block(ref: dict) -> str:
    """The leading author segment of the citation (before the year / first stop)."""
    raw = str(ref.get("raw_entry") or "").strip()
    if not raw:
        return ""
    # Cut at the first year, or the first sentence stop, whichever comes first.
    cut = len(raw)
    year = _PUBLICATION_YEAR.search(raw)
    if year:
        cut = min(cut, year.start())
    stop = re.search(r"\.\s", raw)
    if stop:
        cut = min(cut, stop.start())
    return raw[:cut].strip(" .,")


def _org_acronyms(text: str, cfg: dict) -> list[str]:
    """Organisational acronyms in an author block, WITHOUT mistaking Vancouver
    author initials ("Smith JM, Jones KL") for one. An institutional citation
    leads with the body ("WHO. ...", "EMA: ...") or spells it out with a
    parenthetical acronym ("World Health Organization (WHO)"); author initials do
    neither (a surname always precedes them)."""
    lo = cfg.get("acronym_min_len", 2)
    hi = cfg.get("acronym_max_len", 7)
    out: list[str] = []
    lead = re.match(r"\s*([A-Z][A-Z&]{%d,%d})\b" % (max(lo - 1, 0), hi - 1), text)
    if lead:
        out.append(lead.group(1))
    out.extend(re.findall(r"\(([A-Z][A-Z&]{%d,%d})\)" % (max(lo - 1, 0), hi - 1), text))
    cleaned = [t.replace("&", "").lower() for t in out]
    return [t for t in cleaned if lo <= len(t) <= hi]


def _significant_words(text: str) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z'’-]+", text)
    return [w.lower() for w in words if w.lower() not in _NAME_STOPWORDS]


def _derived_acronym(text: str) -> str | None:
    """Initials of the significant name words (World Health Organization -> who)."""
    initials = "".join(w[0] for w in _significant_words(text))
    return initials.lower() if len(initials) >= 2 else None


def _identity_tokens(ref: dict, cfg: dict) -> list[str]:
    """Tokens that should recur in the real report's host/title if it is the same
    institution: explicit acronyms, a derived acronym, and significant name words."""
    block = _author_block(ref)
    spelled = re.sub(r"\([^)]*\)", " ", block)  # drop a parenthetical acronym before deriving one
    tokens: list[str] = []
    tokens.extend(_org_acronyms(block, cfg))
    derived = _derived_acronym(spelled)
    if derived:
        tokens.append(derived)
    tokens.extend(w for w in _significant_words(spelled) if len(w) >= 4)
    seen: set[str] = set()
    ordered: list[str] = []
    for tok in tokens:
        if tok and tok not in seen:
            seen.add(tok)
            ordered.append(tok)
    return ordered


def _is_organisational_author(ref: dict, cfg: dict) -> bool:
    block = _author_block(ref)
    if not block:
        return False
    low = block.lower()
    if any(re.search(r"(?<!\w)" + re.escape(str(word).strip().lower()) + r"(?!\w)", low)
           for word in cfg.get("org_author_words", [])):
        return True
    return bool(_org_acronyms(block, cfg))


def _looks_report_like(ref: dict, cfg: dict) -> bool:
    blob = " ".join(str(ref.get(k) or "") for k in ("title", "raw_entry", "source_type")).lower()
    return any(word in blob for word in cfg.get("report_like_words", []))


def is_institutional_report(ref: dict) -> bool:
    """A citation whose author is an organisation (report-like content strengthens,
    but an organisational author alone qualifies — WHO/FDA cites are often bare)."""
    cfg = _config()
    if not _is_organisational_author(ref, cfg):
        return False
    from core.resolve import service as resolve_mod

    title = resolve_mod._article_title_candidate(ref) or ref.get("title")
    if not title or len(_significant_words(title)) < cfg.get("min_title_words", 3):
        # A bare organisational author with no distinctive title is not actionable,
        # unless the entry clearly reads as a report.
        return _looks_report_like(ref, cfg)
    return True


def supports(ref: dict) -> bool:
    if ref.get("url"):
        return False
    return is_institutional_report(ref)


# --------------------------------------------------------------------------- #
#  Web search + result discrimination                                         #
# --------------------------------------------------------------------------- #

def _search(query: str, cfg: dict, search_fn=None) -> list[dict] | None:
    return _search_with_provenance(query, cfg, search_fn=search_fn)[0]


def _search_with_provenance(
    query: str, cfg: dict, search_fn=None, backends: list[str] | None = None,
) -> tuple[list[dict] | None, dict]:
    """Run one web search through the SearXNG/Tavily/Mojeek router.

    Returns the results as ``[{"url","title"}]``, an empty list when the engine
    answered but knows of nothing, or ``None`` when no backend answered (no key
    configured, rejected key, rate limit, network). That distinction matters: an
    engine that would not talk to us is not evidence that the report is absent.
    Never raises.

    ``search_fn(query, max_results=...)`` is the single injected seam. It has the
    signature of :func:`core.search.router.search_with_provenance`, so tests drive
    the discriminator without the network or any API key. ``backends`` narrows the
    default router to one round of ``search_rounds``.
    """
    if not query:
        return [], {"outcome": "answered", "selected_backend": None, "attempts": []}
    if search_fn is None:
        from core.resolve import transport_telemetry
        from core.search import router as _search_router
        # The bound run lets keyed backends (Tavily) record credential use.
        search_fn = functools.partial(
            _search_router.search_with_provenance,
            run_dir=transport_telemetry.current_run_dir(),
            **({} if backends is None else {"backends": backends}),
        )
    try:
        return search_fn(query, max_results=cfg.get("max_results", 6))
    except Exception:
        return None, {"outcome": "refused", "selected_backend": None, "attempts": [{
            "backend": "search", "outcome": "refused", "transport_outcome": "network_error",
        }]}


def _host_labels(url: str) -> list[str]:
    host = urllib.parse.urlparse(url).netloc.split(":")[0].lower()
    if host.startswith("www."):
        host = host[4:]
    return [lbl for lbl in host.split(".") if lbl]


def _is_authoritative(url: str, cfg: dict) -> bool:
    labels = _host_labels(url)
    if not labels:
        return False
    tld_labels = {t.lstrip(".").lower() for t in cfg.get("authoritative_tlds", [])}
    if tld_labels & set(labels):
        return True
    return _on_listed_domain(url, cfg)


def _on_listed_domain(url: str, cfg: dict) -> bool:
    """The host is, or is under, one of the configured authoritative domains."""
    host = ".".join(_host_labels(url))
    if not host:
        return False
    for pattern in cfg.get("authoritative_domain_patterns", []):
        pat = str(pattern).strip().lower().lstrip(".")
        if host == pat or host.endswith("." + pat):
            return True
    return False


def _coherence_tier(tokens: list[str], result: dict) -> str | None:
    """Strength of the citation<->result institution match, or None:
      "host"  — an identity token is a host label (who.int for a WHO cite): strong,
                pins the document to the institution's own domain;
      "title" — a token recurs only in the result title: weak corroboration, used
                only when no host-coherent result exists and only on a listed
                authoritative domain (many bodies sit on a shared domain, e.g. europa.eu, where the acronym is not a label)."""
    if not tokens:
        return None
    labels = set(_host_labels(result.get("url", "")))
    if any(tok in labels for tok in tokens):
        return "host"
    title_words = set(_significant_words(result.get("title") or ""))
    if any(tok in title_words for tok in tokens):
        return "title"
    return None


def _title_coherent(
    cited_title: str, result: dict, cfg: dict, *, require_complete: bool = False,
) -> bool:
    """Directional containment: how much of the cited title's significant wording
    recurs in the result title. Robust to the institution suffix web results carry
    (e.g. "... - European Commission"), which a symmetric overlap would penalise."""
    cited = _significant_words(cited_title)
    result_words = set(_significant_words(result.get("title") or ""))
    if not cited or not result_words:
        return False
    hit = sum(1 for w in cited if w in result_words)
    threshold = 1.0 if require_complete else cfg.get("title_overlap_min", 0.6)
    return (hit / len(cited)) >= threshold


_PUBLICATION_YEAR = re.compile(r"(?<!\w)(?:1[89]\d{2}|20\d{2})(?!\w)")


def _citation_year(ref: dict) -> tuple[str | None, bool]:
    """Return one unambiguous cited year and whether the citation has conflicting dates."""
    field_year = str(ref.get("year") or "").strip()
    if _PUBLICATION_YEAR.fullmatch(field_year):
        # The parser has already assigned the publication year. Other numbers
        # in the title or raw citation may describe historical periods and do
        # not override that stronger field.
        return field_year, False
    years: set[str] = set()
    for key in ("title", "raw_entry"):
        years.update(_PUBLICATION_YEAR.findall(str(ref.get(key) or "")))
    if len(years) > 1:
        return None, True
    return (next(iter(years)), False) if years else (None, False)


def _provider_years(result: dict, cited_title: str, cited_year: str) -> set[str]:
    """Publication-year evidence in the result title/path, excluding title dates."""
    url = urllib.parse.urlsplit(str(result.get("url") or ""))
    path = urllib.parse.unquote(url.path)
    cited_title_years = set(_PUBLICATION_YEAR.findall(cited_title))
    evidence = " ".join((str(result.get("title") or ""), path))
    historical_title_years = cited_title_years - {cited_year}
    return set(_PUBLICATION_YEAR.findall(evidence)) - historical_title_years


def _title_numbers_coherent(result: dict, cited_title: str, cited_year: str | None) -> bool:
    """Keep numeric title details aligned while allowing a supported pub-year addition."""
    cited_numbers = set(re.findall(r"\d+", cited_title))
    result_title = str(result.get("title") or "")
    result_numbers = set(re.findall(r"\d+", result_title))
    missing = cited_numbers - result_numbers
    if missing:
        if cited_year is None or missing != {cited_year}:
            return False
        path = urllib.parse.unquote(urllib.parse.urlsplit(str(result.get("url") or "")).path)
        if cited_year not in _PUBLICATION_YEAR.findall(path):
            return False
    return not (result_numbers - cited_numbers - ({cited_year} if cited_year else set()))


def _content_type(url: str) -> str:
    return "pdf" if url.lower().split("?")[0].endswith(".pdf") else "html"


def _choose(ref: dict, results: list[dict], cfg: dict) -> dict | None:
    """Pick only an authoritative result with complete title and institution evidence.

    A host-level institution match is preferred over a title-only one, so who.int
    wins over a cdc.gov page that merely names the WHO.
    """
    from core.resolve import service as resolve_mod

    cited_title = resolve_mod._article_title_candidate(ref) or ref.get("title") or ""
    cited_year, ambiguous_year = _citation_year(ref)
    if ambiguous_year:
        return None
    tokens = _identity_tokens(ref, cfg)
    host_match = None
    title_match = None
    for result in results:
        if not _is_authoritative(result.get("url", ""), cfg):
            continue
        if cited_year is not None:
            provider_years = _provider_years(result, cited_title, cited_year)
            if provider_years != {cited_year}:
                continue
        if not _title_numbers_coherent(result, cited_title, cited_year):
            continue
        if not _title_coherent(
            cited_title, result, cfg, require_complete=True,
        ):
            continue
        tier = _coherence_tier(tokens, result)
        if tier == "host" and host_match is None:
            host_match = result
        elif tier == "title" and title_match is None and _on_listed_domain(
            result.get("url", ""), cfg,
        ):
            # A title-only match is weak: admit it only on a listed shared
            # institutional domain (europa.eu), never on any .gov/.edu host
            # that merely names the cited body (cdc.gov for a WHO report).
            title_match = result
    return host_match or title_match


def _build_query(ref: dict, cfg: dict) -> str:
    from core.resolve import service as resolve_mod

    title = resolve_mod._article_title_candidate(ref) or ref.get("title") or ""
    parts = [f'"{title}"'] if title else []
    block = _author_block(ref)
    if block:
        parts.append(block)
    year = ref.get("year")
    if year:
        parts.append(str(year))
    return " ".join(parts).strip()


def discover(ref: dict, search_fn=None) -> dict | None:
    from core.resolve import service as resolve_mod

    cfg = _config()
    if not is_institutional_report(ref):
        return None
    title = resolve_mod._article_title_candidate(ref) or ref.get("title")
    if not title:
        return {"status": "unverified", "via": NAME,
                "reason": "no usable title for institutional web lookup"}

    query = _build_query(ref, cfg)
    from core.resolve import transport_telemetry
    from core.search import router as _search_router
    # Without a SearXNG address this is one round, the keyed services.
    results: list[dict] | None = None
    chosen = None
    for backends in [None] if search_fn is not None else _search_router.search_rounds() or [None]:
        results, provenance = _search_with_provenance(
            query, cfg, search_fn=search_fn, backends=backends)
        transport_telemetry.record_institutional_search(query, provenance, results or [])
        chosen = _choose(ref, results, cfg) if results else None
        if chosen is not None:
            break
    if results is None:
        # No backend answered (no key, rejected key, rate limit, network). That is
        # a statement about us, not about the report — report it as retryable so it
        # never masquerades as "this report does not exist".
        reason = (
            "web search not performed: no Tavily or Mojeek key is configured"
            if not web_search_configured()
            else "web search did not answer (key rejected, rate-limited, or network failure)"
        )
        return {"status": "unresolved", "via": NAME, "reason": reason}
    if not results:
        return {"status": "unverified", "via": NAME,
                "reason": "no web results for institutional report",
                "resolution_basis": "institutional_web", "existence_confidence": "low"}

    if chosen is None:
        return {"status": "unverified", "via": NAME,
                "reason": "no authoritative, institution-coherent web result",
                "resolution_basis": "institutional_web", "existence_confidence": "low"}

    url = chosen["url"]
    return {
        "status": "resolved",
        "via": NAME,
        "matched_title": chosen.get("title") or title,
        "reason": "institutional report recovered from an authoritative web source",
        "resolution_basis": "institutional_web",
        # Web-recovered, non-scholarly, link-less: never a strong identifier, so
        # confidence is deliberately capped below "high".
        "existence_confidence": "medium",
        # Consumed by the fetch stage: store the retrieved text as
        # externally_corroborated_text so the claim can never be fully green.
        "identity_basis": "web_search",
        "retracted": False,
        "fulltext_exists": True,
        "oa_status": "open",
        "work_type": "report",
        "fulltext_links": [{"url": url, "content_type": _content_type(url)}],
    }
