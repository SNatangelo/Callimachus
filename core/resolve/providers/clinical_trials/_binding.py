#!/usr/bin/env python3
# core/resolve/providers/clinical_trials/_binding.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a fetched registry record is the work the citation names.

A trial id printed in a citation proves only that the trial is registered: an
article reporting the trial prints the same id under its own title. Two facts
decide what the record may prove, and both are read here, never in a
sub-provider:

- ``cites_registry_record``: the citation names the registry entry itself,
  not an article. Its source must be the registry: a registry URL (or the
  ISRCTN record's own DOI), or the registry leading the entry as its author or
  publisher. A registry merely named elsewhere is how an article prints its
  trial number ("ClinicalTrials.gov number, NCT..."), so it is no such sign.
  And the entry must carry no mark of an article: another DOI, a PubMed id,
  a parsed journal (other than the registry), volume, issue or pages,
  journal coordinates in the entry (2016;375:311, 12(4):44, 395:1569-78,
  375, 1823-33 (2016), vol., pp., Article 5) or trial registration wording
  ("Trial registration", "registered at", "ClinicalTrials.gov number"). An
  article whose entry shows neither and points at the registry page reads as
  a registry citation: the cited title must then agree with the record.
- ``cited_title_verdict``: how the cited title compares with the record's
  titles (a registry files several: official and brief, scientific and
  public): ``contradicts`` only when every comparable one grades "mismatch",
  as for a DOI's registered titles; ``agrees`` when a comparable one does
  not; ``absent`` when none is comparable. A title too short to compare as
  token sets and not identical to the cited one gives no verdict of its own.
- ``may_name_the_record``: whether the title lets the number confirm the
  citation. Trials of one field share most of their title, and a drug or a
  disease tells them apart, so every distinctive cited word must be in one of
  the record's titles. A refused title accuses nobody.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlparse

from ...matching.coordinates import _coordinate_value
from ...matching.titles import (
    _title_pair_tokens, _titles_exactly_match, title_flag, title_overlap,
)
from ...word_lists import word_list

# How a trial was run, which tells no trial from another of its field.
_TRIAL_DESIGN_TERMS = frozenset(word_list("title_words", "trial_design_words"))

_REGISTRY_WORDING = re.compile(
    r"\b(?:NCT|ISRCTN)\s?\d+\b|\bclinicaltrials\.gov\b|\[internet\]|\([^()]*\d[^()]*\)", re.IGNORECASE)

_REGISTRY_HOSTS = ("clinicaltrials.gov", "isrctn.com", "euclinicaltrials.eu",
                   "clinicaltrialsregister.eu")
# The ISRCTN registry assigns each record its own DOI.
_REGISTRY_DOI_PREFIXES = ("10.1186/isrctn",)
_REGISTRY_URL_RE = re.compile(
    r"(?<![\w./-])(?:https?://)?(?:[\w-]+\.)*(?:clinicaltrials\.gov|isrctn\.com|euclinicaltrials\.eu"
    r"|clinicaltrialsregister\.eu)/",
    re.IGNORECASE,
)
_REGISTRY_LEAD_RE = re.compile(
    r"^\W*(?:clinicaltrials\.gov\b|ISRCTN\b|EU\s+Clinical\s+Trials\s+Register\b|EU\s+CTR\b"
    r"|Clinical\s+Trials\s+Information\s+System\b|(?:EU\s+)?CTIS\b)",
    re.IGNORECASE,
)
_REGISTRY_NAME_RE = re.compile(
    r"clinicaltrials\.gov|\bISRCTN\b|\bclinical\s+trials?\s+(?:register|information\s+system)"
    r"|\bCTIS\b|\bEU\s+CTR\b|\bnational\s+library\s+of\s+medicine\b",
    re.IGNORECASE,
)
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s,;]+", re.IGNORECASE)
_YEAR = r"(?:1[89]|20)\d{2}"
_PAGE = r"[A-Za-z]?\d+"
_ARTICLE_MARK_RE = re.compile(
    r"\b(?:PMID|PMCID)\b|\bPMC\d+"
    # 2016;375:311, 2016 Nov 3;375(4):e1, 2020;368:m123, 2024, 10:30 (fail-closed)
    rf"|\b{_YEAR}(?:\s+[A-Za-z]{{3,9}}\.?(?:\s+\d{{1,2}})?)?\s*[;,]\s*\d+"
    rf"\s*(?:\(\s*[\w\u2013-]+\s*\))?\s*:\s*{_PAGE}"
    rf"|\b\d+\s*\(\s*\d+(?:[\u2013-]\d+)?\s*\)\s*[:,]\s*{_PAGE}"   # 12(4):44
    rf"|\b\d+\s*:\s*{_PAGE}\s*[\u2013-]\s*{_PAGE}"                    # 395:1569-78
    rf"|\b\d+\s*,\s*{_PAGE}\s*[\u2013-]\s*{_PAGE}\s*\(\s*{_YEAR}\s*\)"  # 375, 1823-1833 (2016)
    rf"|\b{_YEAR}\s*,\s*\d+\s*,\s*{_PAGE}\b"                           # 2031, 9, 123
    r"|\b(?:vol|pp)\.\s*\d+|\b(?:volume|pages?)\s+\d+|\barticle\s+(?:no\.?\s*)?\d+"
    r"|\btrial\s+registration\b|\bregist(?:ered|ration)\s+(?:as|at|with|under|in|number|no)\b"
    r"|\b(?:clinicaltrials\.gov|ISRCTN)\s+(?:registration\s+)?(?:number|no)\b",
    re.IGNORECASE,
)


def _registry_doi(doi: str) -> bool:
    return doi.casefold().startswith(_REGISTRY_DOI_PREFIXES)


def _registry_source(ref: dict, raw: str) -> bool:
    host = (urlparse(str(ref.get("url") or "")).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in _REGISTRY_HOSTS):
        return True
    if _REGISTRY_URL_RE.search(raw) or _REGISTRY_LEAD_RE.search(raw):
        return True
    return any(_registry_doi(doi) for doi in _DOI_RE.findall(raw))


def _article_marked(ref: dict, raw: str) -> bool:
    dois = [str(ref.get("doi") or ""), *_DOI_RE.findall(raw)]
    if any(doi and not _registry_doi(doi) for doi in dois):
        return True
    if any(ref.get(key) for key in ("pmid", "pmcid", "volume", "issue", "pages", "first_page")):
        return True
    # A parsed journal is an article's container unless it is the registry.
    journal = str(ref.get("journal") or "")
    if journal.strip() and not _REGISTRY_NAME_RE.search(journal):
        return True
    return bool(_ARTICLE_MARK_RE.search(raw))


def cites_registry_record(ref: dict) -> bool:
    """True when the citation is to the registry entry, not to an article."""
    raw = str(ref.get("raw_entry") or "")
    return _registry_source(ref, raw) and not _article_marked(ref, raw)


def cites_article_in_full(ref: dict) -> bool:
    """Whether the parser read a title, an author, a year and a journal.

    The registry given as the journal is the registry entry, not an article.
    """
    title = ref.get("title")
    journal = str(_coordinate_value(ref, "container") or ref.get("journal") or "")
    authors = [ref.get("first_author"), *(ref.get("authors") or ())]
    return bool(
        isinstance(title, str) and title.strip()
        and any(isinstance(name, str) and name.strip() for name in authors)
        and ref.get("year")
        and journal.strip()
        and not _REGISTRY_NAME_RE.search(journal)
    )


def _titles(record_titles: str | Iterable[str] | None) -> list[str]:
    if isinstance(record_titles, str):
        record_titles = [record_titles]
    return [t.strip() for t in record_titles or () if isinstance(t, str) and t.strip()]


def cited_title_verdict(ref: dict, record_titles: str | Iterable[str] | None) -> str:
    """``agrees`` | ``contradicts`` | ``absent`` for the cited title vs the record's titles."""
    cited = str(ref.get("title") or "").strip()
    titles = _titles(record_titles)
    if not cited or not titles:
        return "absent"
    overlaps = [overlap for overlap in (title_overlap(title, cited) for title in titles)
                if overlap is not None]
    if not overlaps:
        return "absent"
    if all(title_flag(overlap) == "mismatch" for overlap in overlaps):
        return "contradicts"
    return "agrees"


def may_name_the_record(ref: dict, record_titles: str | Iterable[str] | None) -> bool:
    """Whether no distinctive word of the cited title is missing from the record's titles."""
    cited, titles = str(ref.get("title") or "").strip(), _titles(record_titles)
    if not cited or not titles or any(_titles_exactly_match(cited, title) for title in titles):
        return True
    # The entry's registry wording, and a drug's code beside its name, are no part of the title.
    cited = _REGISTRY_WORDING.sub(" ", cited)
    initials = [
        "".join(word[0] for word in re.findall(r"[^\W_]+", title)).casefold() for title in titles]
    cited = re.sub(
        r"\b[A-Z]{3,6}\b",
        lambda short: " " if any(short[0].casefold() in row for row in initials) else short[0], cited)
    # "Nonsquamous" and "non-squamous" are one word.
    words, recorded = _title_pair_tokens(*(
        re.sub(r"\bnon[-\u2010-\u2015\s]+(?=\w)", "non", text, flags=re.IGNORECASE)
        for text in (cited, " ".join(titles))))
    words -= _TRIAL_DESIGN_TERMS
    return bool(words) and all(
        any(_same_word(word, other) for other in recorded) for word in words)


def _same_word(word: str, other: str) -> bool:
    """One word, or its plural: "chemotherapy", "chemotherapies"."""
    return word == other or _singular(word) == _singular(other)


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def closest_record_title(ref: dict, record_titles: str | Iterable[str] | None) -> str | None:
    """The record title closest to the cited one (the first when nothing compares)."""
    titles = _titles(record_titles)
    if not titles:
        return None
    cited = str(ref.get("title") or "").strip()
    if not cited:
        return titles[0]
    scored = [(title_overlap(title, cited), i) for i, title in enumerate(titles)]
    best = max(scored, key=lambda item: (-1.0 if item[0] is None else item[0], -item[1]))
    return titles[best[1]]
