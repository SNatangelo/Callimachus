# core/resolve/retraction_signals.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic retraction signals read from provider metadata.

One home for the rules every provider site applies, so they cannot drift
apart again.
"""
from __future__ import annotations

from collections.abc import Mapping

import html
import re
import urllib.parse


_URL_DOI_PREFIXES = (
    "https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/",
    "doi.org/", "dx.doi.org/",
)


# The tail of a SICI-shaped DOI just before its check character, as in
# "...<425::AID-JBM3>3.0.CO;2-#": the "(SICI)" token is optional (Wiley
# 2000-2001 DOIs omit it), the version/type/check tail is not.
_SICI_CHECK_TAIL = re.compile(r">\d+\.\d+\.[a-z0-9]{2};\d+-$", re.IGNORECASE)


def normalise_doi(raw: str) -> str:
    """Normalise a DOI string: lowercase, strip URL/doi: prefixes, percent-decode.

    Whitespace after a ``doi:`` prefix is dropped. A URL form loses its
    ``?query`` (a bare trailing ``?`` included) first, then a non-empty
    ``#fragment``; a bare DOI keeps both (they can be part of it). A trailing
    bare ``#`` stays only where a SICI-shaped DOI puts its check character
    (``...>3.0.CO;2-#``); on any other DOI it is an empty fragment and is dropped.
    The first ``#`` starts the fragment (RFC 3986), so a SICI check ``#``
    followed by a fragment is lost unless written as ``%23``.
    """
    doi = raw.strip()
    from_url = False
    for prefix in _URL_DOI_PREFIXES + ("doi:",):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix):].lstrip()
            from_url = prefix != "doi:"
            break
    if from_url:
        doi = doi.split("?", 1)[0]
        head, hash_mark, fragment = doi.partition("#")
        if fragment or (hash_mark and not _SICI_CHECK_TAIL.search(urllib.parse.unquote(head))):
            doi = head
    # Decode first: "%41" is "A", which must lowercase like a literal "A".
    return urllib.parse.unquote(doi).lower().strip().strip("/")


_MARKUP = re.compile(r"</?[A-Za-z][^<>]*>")
_SPACE = re.compile(r"\s+")
_RETRACTED_TAG = r"(?i:\[\s*retracted(?:\s+article)?\s*\]|\(\s*retracted(?:\s+article)?\s*\))"
_COLON = r"\s*:"
# The dash-separated and period forms are common in ordinary titles ("Withdrawn
# - a memoir", "Retracted. A history"), so they count only when the marker
# word(s) are written in capitals, as publishers stamp them.
_CAPS_SEPARATOR = r"(?:\s*[–—]|\s+-\s)"
_CAPS_RETRACTED = r"RETRACTED(?:\s+ARTICLE|\s+CHAPTER|\s+AND\s+REPLACED)?"
# Editorial markers publishers put on the retracted work itself. A bare
# leading word "Retracted" is not one: "Retracted publications in oncology"
# is an ordinary title, so the word must be followed by a separator.
_TITLE_PREFIX = re.compile(
    r"^(?:"
    + _RETRACTED_TAG
    + r"|(?i:retracted(?:\s+article|\s+chapter|\s+and\s+replaced)?" + _COLON + r")"
    + r"|" + _CAPS_RETRACTED + r"(?:" + _CAPS_SEPARATOR + r"|\s*\.)"
    + r"|(?i:withdrawn" + _COLON + r")"
    + r"|WITHDRAWN" + _CAPS_SEPARATOR
    + r"|(?i:removed\s*:"
    r"|temporary\s+removal\s*:"
    r"|notice\s+of\s+retraction\b(?!\s+and\s+replacement)\s*:?)"
    r")",
)
_TITLE_SUFFIX = re.compile(
    r"(?:" + _RETRACTED_TAG + r"|\s+[-–—]\s+RETRACTED)\s*\.?$",
)


def _clean_title(title: str) -> str:
    """Plain text of a provider title; markup may arrive escaped twice."""
    text = title
    for _ in range(2):
        text = _MARKUP.sub(" ", html.unescape(text))
    return _SPACE.sub(" ", text).strip()


def strip_title_marker(title: str) -> str | None:
    """The title without a publisher's leading/trailing retraction marker.

    Original casing is kept. None when the title carries no marker, so the
    caller can tell "no marker" from "marker only" (an empty string).
    """
    if not isinstance(title, str):
        return None
    text = _clean_title(title)
    found = False
    prefix = _TITLE_PREFIX.match(text)
    if prefix:
        text, found = text[prefix.end():].strip(), True
    suffix = _TITLE_SUFFIX.search(text)
    if suffix:
        text, found = text[:suffix.start()].strip(), True
    return text if found else None


def title_marks_retraction(title: object) -> bool:
    """True when a provider title carries a publisher's retraction marker.

    Recognised leading, in any case: ``RETRACTED:``, ``RETRACTED ARTICLE:``,
    ``RETRACTED CHAPTER:``, ``Retracted and replaced:``, ``WITHDRAWN:``,
    ``REMOVED:``, ``TEMPORARY REMOVAL:``, ``Notice of Retraction``. Recognised
    leading in capitals only (the lower-case forms are ordinary titles such as
    "Withdrawn - a memoir"): ``RETRACTED -``/``–``/``—``, ``RETRACTED.``,
    ``WITHDRAWN -``/``–``/``—``. Recognised at either end, in any case:
    ``[RETRACTED]``, ``(Retracted Article)``. Recognised trailing, in capitals
    only: `` - RETRACTED`` (spaced dash required; "Love - retracted" is not a
    marker). Inline and escaped markup is ignored. A title that ends
    "(Retraction Notice)" is a notice's own title and is not a marker.
    """
    return strip_title_marker(title) is not None


# Crossref update types that withdraw the work itself. A partial retraction
# leaves the rest of the work standing and is not a retraction of it. Corrections, errata, expressions of concern, addenda and
# new versions are never a retraction.
_RETRACTION_UPDATE_TYPES = frozenset({"retraction", "withdrawal", "removal"})
_PARTIAL_UPDATE_TYPES = frozenset({"partial_retraction"})
_REINSTATEMENT_UPDATE_TYPES = frozenset({"reinstatement"})
_UPDATE_TYPE_SEPARATORS = re.compile(r"[\s\-]+")


def _update_type(entry: dict) -> str:
    kind = entry.get("type")
    if not isinstance(kind, str):
        return ""
    return _UPDATE_TYPE_SEPARATORS.sub("_", kind.strip().casefold())


def _update_date(entry: dict) -> tuple[int, ...] | None:
    updated = entry.get("updated")
    parts = updated.get("date-parts") if isinstance(updated, dict) else None
    first = parts[0] if isinstance(parts, list) and parts else None
    if not isinstance(first, list) or not first:
        return None
    if not all(type(part) is int for part in first[:3]):
        return None
    return tuple(first[:3])


def _update_entries(msg: object, key: str) -> list[dict]:
    entries = msg.get(key) if isinstance(msg, dict) else None
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _own_doi_keys(msg: object, dois) -> set[str]:
    candidates = list(dois or ())
    if isinstance(msg, dict):
        candidates.append(msg.get("DOI"))
    return {
        normalise_doi(value) for value in candidates
        if isinstance(value, str) and value.strip()
    } - {""}


def _entry_targets(entry: dict, own: set[str]) -> bool:
    target = entry.get("DOI")
    return isinstance(target, str) and normalise_doi(target) in own


# Update types of a notice whose title restates the notified work's title
# ("Retracted: <title>"). Any other type (correction, erratum, addendum,
# comment, clarification, new version, a blank or unknown type) is a work in its
# own right, so its ``update-to`` does not make the record a notice.
_NOTICE_UPDATE_TYPES = (
    _RETRACTION_UPDATE_TYPES | _PARTIAL_UPDATE_TYPES | _REINSTATEMENT_UPDATE_TYPES
    | frozenset({"expression_of_concern"})
)


def _entry_aims_elsewhere(entry: dict, own: set[str]) -> bool:
    """A notice-type ``update-to`` entry that names another work, or names no target."""
    if _update_type(entry) not in _NOTICE_UPDATE_TYPES:
        return False
    target = entry.get("DOI")
    key = normalise_doi(target) if isinstance(target, str) else ""
    return key not in own


def _updates_of(msg: object, own: set[str], kinds: frozenset[str]) -> list[dict]:
    """``updated-by`` entries plus ``update-to`` entries aimed at the record itself."""
    found = [e for e in _update_entries(msg, "updated-by") if _update_type(e) in kinds]
    found += [
        e for e in _update_entries(msg, "update-to")
        if _update_type(e) in kinds and _entry_targets(e, own)
    ]
    return found


def _later(date: tuple[int, ...], other: tuple[int, ...]) -> bool:
    """True only when ``date`` is provably after ``other`` at the precision both share."""
    for mine, theirs in zip(date, other):
        if mine != theirs:
            return mine > theirs
    return False


def _standing(retractions: list[dict], reinstatements: list[dict]) -> bool:
    """Same rule as the Retraction Watch loader, failing closed: a reinstatement
    lifts the retractions only when it is provably later than every one of them;
    an undated or equally imprecise date leaves the retraction standing."""
    if not retractions:
        return False
    retraction_dates = [_update_date(e) for e in retractions]
    if any(date is None for date in retraction_dates):
        return True
    reinstatement_dates = [d for d in (_update_date(e) for e in reinstatements) if d]
    return not any(
        all(_later(lifted, date) for date in retraction_dates)
        for lifted in reinstatement_dates
    )


def crossref_marks_retraction(msg: object, dois=()) -> bool:
    """True when a Crossref work record carries a standing retraction update.

    Reads ``updated-by`` entries and ``update-to`` entries that point at the
    record's own DOI (``dois`` adds the requested DOI and aliases).
    """
    own = _own_doi_keys(msg, dois)
    return _standing(
        _updates_of(msg, own, _RETRACTION_UPDATE_TYPES),
        _updates_of(msg, own, _REINSTATEMENT_UPDATE_TYPES),
    )


def crossref_is_retraction_notice(msg: object, dois=()) -> bool:
    """True when the record is a retraction-type notice for another work.

    Only an ``update-to`` entry of a notice type (retraction, withdrawal,
    removal, partial retraction, expression of concern, reinstatement) that
    names a different DOI, or names none, makes the record a notice: its title
    often repeats the notified work's "Retracted: <title>". An entry of any other
    type (correction, erratum, addendum, comment, clarification, new version,
    blank or unknown) does not: a retracted correction is itself a retracted
    work. A record with no such entry cannot be told apart from a retracted
    work, so it is not a notice.
    """
    own = _own_doi_keys(msg, dois)
    return any(_entry_aims_elsewhere(entry, own) for entry in _update_entries(msg, "update-to"))


def _rw_flags(dois, rw_lookup) -> bool:
    seen = set()
    for doi in dois:
        if not isinstance(doi, str) or not doi.strip() or doi.casefold() in seen:
            continue
        seen.add(doi.casefold())
        if rw_lookup(doi):
            return True
    return False


RETRACTION_BASIS_STRUCTURED = "structured"
RETRACTION_BASIS_TITLE_MARKER = "title_marker"
RETRACTION_BASIS_RETRACTION_WATCH = "retraction_watch"
# Which signal flagged a record: provider update metadata or MEDLINE
# publication types, a publisher's title marker, or Retraction Watch.
RETRACTION_BASIS = (
    RETRACTION_BASIS_STRUCTURED,
    RETRACTION_BASIS_TITLE_MARKER,
    RETRACTION_BASIS_RETRACTION_WATCH,
)


def _notice_by_lookup(dois, notice_lookup) -> bool:
    """True when ``notice_lookup`` (doi -> bool) names any DOI as a retraction notice."""
    if notice_lookup is None:
        return False
    seen = set()
    for doi in dois:
        if not isinstance(doi, str) or not doi.strip() or doi.casefold() in seen:
            continue
        seen.add(doi.casefold())
        if notice_lookup(doi):
            return True
    return False


def crossref_retraction_basis(
    msg: object, *, title: object, dois, rw_lookup, notice_lookup=None,
) -> str | None:
    """The signal that flags one Crossref work record retracted, or None.

    Structured update metadata first, then the title marker (not on a notice
    for another work, whose title often repeats "Retracted: <title>", not on a
    record ``notice_lookup`` names as a notice, and not on a record whose
    retraction was lifted by a reinstatement), then Retraction Watch for every
    DOI the record answers to.
    """
    all_dois = list(dois or ())
    if isinstance(msg, dict) and isinstance(msg.get("DOI"), str):
        all_dois.append(msg["DOI"])
    own = _own_doi_keys(msg, all_dois)
    retractions = _updates_of(msg, own, _RETRACTION_UPDATE_TYPES)
    if _standing(retractions, _updates_of(msg, own, _REINSTATEMENT_UPDATE_TYPES)):
        return RETRACTION_BASIS_STRUCTURED
    # A reinstated retraction is settled by the structured history; the
    # deposited "RETRACTED:" title is not evidence against it.
    reinstated = bool(retractions)
    if (not reinstated and title_marks_retraction(title)
            and not crossref_is_retraction_notice(msg, all_dois)
            and not _notice_by_lookup(all_dois, notice_lookup)):
        return RETRACTION_BASIS_TITLE_MARKER
    if _rw_flags(all_dois, rw_lookup):
        return RETRACTION_BASIS_RETRACTION_WATCH
    return None


def crossref_record_retracted(
    msg: object, *, title: object, dois, rw_lookup, notice_lookup=None,
) -> bool:
    """Retraction verdict for one Crossref work record (see the basis function)."""
    return crossref_retraction_basis(
        msg, title=title, dois=dois, rw_lookup=rw_lookup, notice_lookup=notice_lookup,
    ) is not None


_EPMC_RETRACTED_PUB_TYPES = frozenset({"retracted publication"})
_EPMC_NOTICE_PUB_TYPES = frozenset({"retraction of publication"})
_EPMC_RETRACTED_COMMENT_TYPES = frozenset({"retraction in", "retracted and republished in"})
_EPMC_NOTICE_COMMENT_TYPES = frozenset({"retraction of", "partial retraction of"})


def _epmc_pub_types(rec: object) -> set[str]:
    block = rec.get("pubTypeList") if isinstance(rec, dict) else None
    raw = block.get("pubType") if isinstance(block, dict) else None
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return set()
    return {_SPACE.sub(" ", item.strip().casefold()) for item in raw if isinstance(item, str)}


def _epmc_comment_types(rec: object) -> set[str]:
    block = rec.get("commentCorrectionList") if isinstance(rec, dict) else None
    raw = block.get("commentCorrection") if isinstance(block, dict) else None
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return set()
    return {
        _SPACE.sub(" ", item["type"].strip().casefold())
        for item in raw
        if isinstance(item, dict) and isinstance(item.get("type"), str)
    }


def europepmc_marks_retraction(rec: object) -> bool:
    """True when a Europe PMC (MEDLINE-indexed) record is flagged retracted."""
    return bool(
        _epmc_pub_types(rec) & _EPMC_RETRACTED_PUB_TYPES
        or _epmc_comment_types(rec) & _EPMC_RETRACTED_COMMENT_TYPES
    )


def europepmc_is_retraction_notice(rec: object) -> bool:
    return bool(
        _epmc_pub_types(rec) & _EPMC_NOTICE_PUB_TYPES
        or _epmc_comment_types(rec) & _EPMC_NOTICE_COMMENT_TYPES
    )


_PUBMED_RETRACTED_PUB_TYPES = frozenset({"retractedpublication"})
_PUBMED_NOTICE_PUB_TYPES = frozenset({"retractionofpublication"})
_PUBMED_RETRACTED_REF_TYPES = frozenset({"retractionin", "retractedandrepublishedin"})
_PUBMED_NOTICE_REF_TYPES = frozenset({"retractionof", "partialretractionof"})


def _compact_types(values: object) -> set[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set, frozenset)):
        return set()
    return {_SPACE.sub("", item).casefold() for item in values if isinstance(item, str)}


def pubmed_marks_retraction(publication_types, comment_ref_types) -> bool:
    """True when MEDLINE data flags the article retracted.

    ``publication_types`` are the PublicationType texts; ``comment_ref_types``
    the CommentsCorrections RefType values. Spacing and case are ignored.
    """
    return bool(
        _compact_types(publication_types) & _PUBMED_RETRACTED_PUB_TYPES
        or _compact_types(comment_ref_types) & _PUBMED_RETRACTED_REF_TYPES
    )


def pubmed_is_retraction_notice(publication_types, comment_ref_types) -> bool:
    """True when MEDLINE data says the record is a notice retracting another work."""
    return bool(
        _compact_types(publication_types) & _PUBMED_NOTICE_PUB_TYPES
        or _compact_types(comment_ref_types) & _PUBMED_NOTICE_REF_TYPES
    )


def pubmed_retraction_basis(
    publication_types, comment_ref_types, *, title: object, notice_lookup=None, dois=(),
) -> str | None:
    """The signal that flags one PubMed record retracted, or None: structured
    data, else title marker unless the record is itself a notice (by MEDLINE data
    or by ``notice_lookup`` on the record's ``dois``). Retraction Watch is applied
    by the caller."""
    if pubmed_marks_retraction(publication_types, comment_ref_types):
        return RETRACTION_BASIS_STRUCTURED
    if (title_marks_retraction(title)
            and not pubmed_is_retraction_notice(publication_types, comment_ref_types)
            and not _notice_by_lookup(list(dois or ()), notice_lookup)):
        return RETRACTION_BASIS_TITLE_MARKER
    return None


def pubmed_record_retracted(
    publication_types, comment_ref_types, *, title: object, notice_lookup=None, dois=(),
) -> bool:
    """Retraction verdict for one PubMed record (see the basis function)."""
    return pubmed_retraction_basis(
        publication_types, comment_ref_types, title=title,
        notice_lookup=notice_lookup, dois=dois,
    ) is not None


def europepmc_retraction_basis(
    rec: object, *, title: object, dois, rw_lookup, notice_lookup=None,
) -> str | None:
    """The signal that flags one Europe PMC record retracted, or None (same order
    as Crossref)."""
    all_dois = list(dois or ())
    if europepmc_marks_retraction(rec):
        return RETRACTION_BASIS_STRUCTURED
    if (title_marks_retraction(title)
            and not europepmc_is_retraction_notice(rec)
            and not _notice_by_lookup(all_dois, notice_lookup)):
        return RETRACTION_BASIS_TITLE_MARKER
    if _rw_flags(all_dois, rw_lookup):
        return RETRACTION_BASIS_RETRACTION_WATCH
    return None


def europepmc_record_retracted(
    rec: object, *, title: object, dois, rw_lookup, notice_lookup=None,
) -> bool:
    """Retraction verdict for one Europe PMC record (see the basis function)."""
    return europepmc_retraction_basis(
        rec, title=title, dois=dois, rw_lookup=rw_lookup, notice_lookup=notice_lookup,
    ) is not None


_ADMITTED_IDENTITY_STATUSES = frozenset({"identified", "identified_with_errors"})


def _record_keys(record: Mapping) -> set[tuple[str, str]]:
    """The DOI and PMID a stored provider record names as its own."""
    keys = set()
    for scheme in ("doi", "pmid"):
        value = record.get(scheme)
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str) and value.strip():
            keys.add((scheme, value.strip().casefold()))
    return keys


def selected_record_attempts(resolution: Mapping) -> list[Mapping]:
    """Resolved attempts that describe the record a resolution selected.

    The stored resolution of a record not admitted as the cited work names no
    identifier of its own; it keeps the ``via`` and ``matched_title`` it was
    read from.  The attempts carrying both are that record, and an attempt
    sharing a DOI or PMID with them is the same record as another provider read
    it.  Any other attempt (a candidate Resolve rejected as another work, a
    title-only record of another DOI) says nothing about the selected record.
    Resolve applies the same rule before it withholds a flag, so the report and
    the attestation gate find every flag it withheld.
    """
    via, title = resolution.get("via"), resolution.get("matched_title")
    if not (isinstance(via, str) and via and isinstance(title, str) and title):
        return []
    attempts = [a for a in resolution.get("attempts") or () if isinstance(a, Mapping)]
    own = [a for a in attempts if a.get("via") == via and a.get("matched_title") == title]
    keys = set().union(*(_record_keys(a) for a in own))
    return [
        a for a in attempts
        if a.get("status") == "resolved"
        and (any(a is o for o in own) or keys & _record_keys(a))
    ]


# Rows that carry a resolution Resolve selected under another basis and via:
# an inline fetch repair, the exception it raised, and a back-reference that
# copied its antecedent's resolution ("Id.", "supra note N").
_CARRIED_RESOLUTION_BASES = frozenset({"fetch_repair", "repair_exception", "cross_reference"})


def _selected_record_origin(resolution: Mapping) -> tuple[object, object]:
    """The basis and via under which Resolve selected the record a resolution carries.

    A fetch repair, its exception and a back-reference rewrite the row's
    ``resolution_basis`` and ``via`` but keep Resolve's evidence profile (with
    its own ``resolution_basis``), matched title and attempts.  The repair
    records the via it started from (``fetch_repair.original_via``; its
    exception, the trigger ``via=...``), and a back-reference copies that
    record of its antecedent's.  A back-reference to an unrepaired antecedent
    names no via (``None``).  A repair of a reference Resolve did not leave
    ``resolved`` carries no selected record.
    """
    basis, via = resolution.get("resolution_basis"), resolution.get("via")
    if basis not in _CARRIED_RESOLUTION_BASES:
        return basis, via
    profile = resolution.get("evidence_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    repair, failure = profile.get("fetch_repair"), profile.get("repair_exception")
    if isinstance(repair, Mapping):
        if repair.get("original_status") != "resolved":
            return None, None
        via = repair.get("original_via")
    elif isinstance(failure, Mapping):
        trigger = failure.get("trigger")
        via = trigger[len("via="):] if isinstance(trigger, str) and trigger.startswith("via=") else None
    else:
        via = None
    return profile.get("resolution_basis"), via


def retraction_flag_withheld(resolution: Mapping | None) -> bool:
    """Resolve withheld a retraction flag from a record not admitted as the cited work.

    Resolve never projects the retraction status of a ``resolved``
    metadata-search record whose identity did not pass bibliographic
    admission: the work reads ``retracted: False`` with an ``unknown``
    retraction check, and a flag on the record stays only in the attempts that
    describe it (``selected_record_attempts``).  Derived from the stored
    resolution (its basis, its adjudication and its attempts), so an existing
    Library needs no migration, also when a fetch repair or a back-reference
    carries it (``_selected_record_origin``).  A missing adjudication is not an
    admission, and a record that cannot be placed among the attempts (a
    back-reference, which names no via of its own; an origin no stored field
    names) is stood for by every resolved attempt with its matched title:
    fail closed.  The attestation snapshot, which carries no attempts, states the
    derived fact as ``retraction_flag_withheld``.
    """
    if not isinstance(resolution, Mapping):
        return False
    if resolution.get("retraction_flag_withheld") is True:
        return True
    basis, via = _selected_record_origin(resolution)
    if resolution.get("retracted") or basis != "metadata_search":
        return False
    profile = resolution.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, Mapping) else None
    if isinstance(adjudication, Mapping) and (
        adjudication.get("identity_status") in _ADMITTED_IDENTITY_STATUSES
    ):
        return False
    title = resolution.get("matched_title")
    attempts = [a for a in resolution.get("attempts") or () if isinstance(a, Mapping)]
    selected = selected_record_attempts({"via": via, "matched_title": title, "attempts": attempts})
    if not selected:
        selected = [
            attempt for attempt in attempts
            if attempt.get("status") == "resolved"
            and isinstance(title, str) and title and attempt.get("matched_title") == title
        ]
    return any(attempt.get("retracted") is True for attempt in selected)


def retraction_unverifiable(resolution: Mapping | None) -> bool:
    """A resolved reference whose retraction status Resolve had to withhold.

    Whether the cited work is retracted is then unverifiable: neither clean
    nor retracted, and not counted in ``sources_retracted``; no operator
    identity attestation may admit its source.  A reference that did not stay
    ``resolved`` (a wholly mismatched candidate) already reports its identity
    as unconfirmed and keeps its own treatment.
    """
    return (
        isinstance(resolution, Mapping)
        and resolution.get("status") == "resolved"
        and retraction_flag_withheld(resolution)
    )
