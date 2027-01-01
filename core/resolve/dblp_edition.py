# core/resolve/dblp_edition.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure DBLP edition logic: venue scope, name keys and the absence rule.

No I/O.  Works are any objects exposing ``record_id``, ``title`` and
``authors`` (see ``dblp_sparql.DblpWork``).  Absence is concluded only from a
pinned (closed) edition and only when every independent guard is clear.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import re

from core.resolve.providers._issue_common import text_key
from core.shared.dblp_venue_contract import DBLP_EDITIONS, DBLP_VENUES, DblpEdition
from .word_lists import word_list

_LEADING = set(word_list("venue_words", "words_before_a_meeting"))
_ORDINAL = re.compile(r"\d+(?:st|nd|rd|th)")
_YEAR = re.compile(r"(?:19|20)\d\d")
_NEAR_JACCARD = 0.50
_NOT_EVALUATED = "not_evaluated"
_NO_AUTHOR = set(word_list("author_words", "more_authors_marks"))
_DIGRAPH = re.compile(r"([aou])e")


def cited_venue_scope(venue_text: object, year: object) -> tuple[DblpEdition, str] | None:
    """Return the catalogued edition and how the citation designates it."""
    if not isinstance(venue_text, str) or type(year) is not int:
        return None
    tokens = text_key(venue_text).split()
    if any(_YEAR.fullmatch(t) and t != str(year) for t in tokens):
        return None
    tokens = [t for t in tokens if t != str(year)]
    if tokens[:1] == ["in"]:
        tokens = tokens[1:]
    core = [t for t in tokens if not _ORDINAL.fullmatch(t)]
    while core[:1] and core[0] in _LEADING:
        core = core[1:]
    formal: list[DblpEdition] = []
    acronym: list[DblpEdition] = []
    for edition in DBLP_EDITIONS.values():
        if edition.year != year:
            continue
        venue = DBLP_VENUES[edition.venue]
        short = {a for a in venue.acronym_aliases if " " not in a}

        def forms(items: list[str]) -> list[str]:
            out = [" ".join(items)]
            if len(items) > 1 and items[-1] in short:
                out.append(" ".join(items[:-1]))
            return out

        if any(f in edition.formal_aliases for f in forms(tokens)):
            formal.append(edition)
        if any(f in venue.acronym_aliases for f in forms(core)):
            acronym.append(edition)
    for found, scope in ((formal, "formal_volume"), (acronym, "acronym")):
        if len(found) > 1:
            return None
        if found:
            return found[0], scope
    return None


def surname_text(name: object) -> str:
    """Surname as written ("Surname, Given" or "Given Surname"), homonym suffix removed."""
    text = " ".join(str(name or "").split())
    parts = text.split()
    if len(parts) > 1 and re.fullmatch(r"\d{4}", parts[-1]):
        text = " ".join(parts[:-1])
    if "," in text:
        return text.split(",", 1)[0].strip()
    return text.rsplit(" ", 1)[-1] if text else ""


def surname(name: object) -> str:
    return text_key(surname_text(name))


def canonical_toc_sha256(members) -> str:
    lines = sorted(f"{m.record_id}\x1f{text_key(m.title)}" for m in members)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def edition_is_closed(edition: DblpEdition, members) -> bool:
    """True only when the fetched TOC equals the audited pin and a publisher index backs it."""
    return (
        edition.toc_sha256 is not None and canonical_toc_sha256(members) == edition.toc_sha256
        and edition.member_count == len(members)
        and bool(edition.publisher_index_url) and bool(edition.publisher_index_sha256)
    )


def cited_venue_text(ref: dict) -> str | None:
    for key in ("booktitle", "journal"):
        value = ref.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def cited_year(ref: dict) -> int | None:
    value = ref.get("year")
    if type(value) is int:
        return value
    text = str(value).strip() if isinstance(value, str) else ""
    return int(text) if len(text) == 4 and text.isdigit() else None


def cited_surnames(ref: dict) -> list[str]:
    authors = ref.get("authors")
    names = [a for a in authors if isinstance(a, str)] if isinstance(authors, list) else []
    if not names and isinstance(ref.get("first_author"), str):
        names = [ref["first_author"]]
    return [s for s in (surname(n) for n in names if text_key(n) not in _NO_AUTHOR) if s]


def search_words(title: str) -> list[str]:
    words = list(dict.fromkeys(t for t in text_key(title).split() if len(t) >= 4 and t.isalpha()))
    return sorted(words, key=lambda w: (-len(w), w))[:3]


def title_is_substantive(title: object) -> bool:
    """At least four tokens, three of them alphabetic: short titles collide too easily."""
    tokens = text_key(title).split()
    return len(tokens) >= 4 and sum(t.isalpha() for t in tokens) >= 3


def shares_cited_authors(cited_surname_keys, authors) -> bool:
    """The first cited surname and at least one other distinct cited surname are authors."""
    cited = list(dict.fromkeys(text_key(s) for s in cited_surname_keys if text_key(s)))
    if len(cited) < 2:
        return False
    first = cited[0].split()[-1]
    others = {s.split()[-1] for s in cited[1:]} - {first}
    tails = {surname(a).split()[-1] for a in authors if surname(a)}
    return first in tails and bool(others & tails)


def _name_forms(key: str) -> set[str]:
    """Each word of a folded name and each run of adjacent words joined
    ("de marco" -> de, marco, demarco), with ae/oe/ue read as a/o/u (Mueller is Müller)."""
    tokens = key.split()
    runs = {"".join(tokens[i:j]) for i in range(len(tokens)) for j in range(i + 1, len(tokens) + 1)}
    return {_DIGRAPH.sub(r"\1", run) for run in runs}


def _named_among(cited_key: str, author_forms: set[str]) -> bool:
    """A cited surname matches a word or joined words of an author's name, or ends one
    ("Marco" read from "Tom De Marco" against DBLP "Tom DeMarco")."""
    whole = _DIGRAPH.sub(r"\1", cited_key.replace(" ", ""))
    return bool(_name_forms(cited_key) & author_forms) or (
        len(whole) >= 4 and any(form.endswith(whole) for form in author_forms))


def lists_all_cited_authors(cited_surname_keys, authors) -> bool:
    """Every distinct cited surname (at least two) is among the authors.

    Any word of a DBLP name counts, so a variant spelling of a cited surname
    (De Marco/DeMarco, García/García-López, Zhang Wei/Wei Zhang, Müller/Mueller)
    still reads as listed: doubt then abstains."""
    keys = {text_key(s) for s in cited_surname_keys if text_key(s)}
    cited = {k for k in keys if k not in _NO_AUTHOR and k.split()[-1] not in _NO_AUTHOR}
    forms = [_name_forms(" ".join(t for t in text_key(a).split() if not t.isdigit())) for a in authors]
    return len(cited) >= 2 and all(any(_named_among(c, f) for f in forms) for c in cited)


def _given_initial(name: str) -> str:
    """First letter of the given name ("Surname, Given" or "Given Surname"), or ''."""
    parts = name.split()
    if len(parts) > 1 and re.fullmatch(r"\d{4}", parts[-1]):
        parts = parts[:-1]
    text = " ".join(parts)
    given = text.split(",", 1)[1] if "," in text else text.rsplit(" ", 1)[0] if " " in text else ""
    return text_key(given)[:1]


def _has_pair(tokens: list[str], first: str, second: str) -> bool:
    return any(a == first and b == second for a, b in zip(tokens, tokens[1:]))


def _truncated(key: str) -> bool:
    tokens = key.split()
    return key in _NO_AUTHOR or "others" in tokens or _has_pair(tokens, "et", "al")


def _raw_entry_truncated(raw: object) -> bool:
    tokens = text_key(raw).split()
    return _has_pair(tokens, "et", "al") or _has_pair(tokens, "and", "others")


def full_author_list_matches(ref: dict, dblp_authors) -> bool:
    """The complete cited author list equals DBLP's ordered list, position by position.

    Surname tails must agree; first initials must agree where both sides give a
    given name.  Any truncation marker, missing list or length difference abstains.
    """
    authors = ref.get("authors") if isinstance(ref, dict) else None
    if not isinstance(authors, list) or not authors or not dblp_authors:
        return False
    if not all(isinstance(a, str) and text_key(a) for a in authors):
        return False
    if any(_truncated(text_key(a)) for a in authors) or _raw_entry_truncated(ref.get("raw_entry")):
        return False
    if len(authors) != len(dblp_authors):
        return False
    for cited, listed in zip(authors, dblp_authors):
        left, right = _tail(surname(cited)), _tail(surname(listed))
        if not left or left != right:
            return False
        a, b = _given_initial(cited), _given_initial(str(listed))
        if a and b and a != b:
            return False
    return True


def titles_near(a: object, b: object) -> bool:
    return squashed(a) == squashed(b) or token_jaccard(a, b) >= _NEAR_JACCARD


@lru_cache(maxsize=262144)
def _title_forms(value: str) -> tuple[frozenset[str], str]:
    """Token set and squashed key of one title; cached because the near-match
    scan compares each citation with tens of thousands of DBLP titles."""
    key = text_key(value)
    return frozenset(key.split()), key.replace(" ", "")


def _forms(value: object) -> tuple[frozenset[str], str]:
    return _title_forms(value) if isinstance(value, str) else _title_forms(str(value or ""))


def title_read_reliably(ref: dict) -> bool:
    """The parsed title appears verbatim in the raw entry, as the shared issue
    contract requires before any absence (``_issue_common.target_status``)."""
    key = text_key(ref.get("title"))
    return bool(key) and key in text_key(ref.get("raw_entry"))


def token_jaccard(a: object, b: object) -> float:
    left, right = _forms(a)[0], _forms(b)[0]
    return len(left & right) / len(left | right) if left and right else 0.0


def squashed(value: object) -> str:
    """Key with spaces removed, so "l2" and "l 2" (math notation) compare equal."""
    return _forms(value)[1]


def title_matches(cited_title: object, members) -> list[int]:
    key = squashed(cited_title)
    return [i for i, m in enumerate(members) if key and squashed(m.title) == key]


def _obs_text(key: str, value: str) -> dict:
    return {"key": key, "value_type": "text", "text_value": value, "integer_value": None}


def _obs_int(key: str, value: int) -> dict:
    return {"key": key, "value_type": "integer", "text_value": None, "integer_value": value}


def _tail(surname_key: str) -> str:
    return surname_key.split()[-1] if surname_key else ""


def _near(key: str, flat: str, other: object) -> bool:
    return squashed(other) == flat or token_jaccard(key, other) >= _NEAR_JACCARD


def classify(cited_title, cited_year, cited_surnames, main_members, union_rows,
             stream_rows, text_hits, *, closed: bool,
             variant_titles: tuple[str, ...] = ()) -> tuple[str, int | None, list[dict]]:
    """Return (target_status, member order, observations).

    ``venue_scope`` is added by the adapter, which alone knows how the venue
    was designated.  Order indexes ``main_members`` as given.  The closed member
    set for absence is the DBLP TOC plus ``variant_titles`` (publisher titles
    DBLP does not carry); a cited title matching a variant never yields
    absence, and presence is confirmed from the DBLP TOC alone.
    """
    observations = [
        _obs_int("edition_year", int(cited_year)),
        _obs_int("toc_member_count", len(main_members)),
        _obs_text("toc_sha256", canonical_toc_sha256(main_members)),
    ]
    scan, guard = _NOT_EVALUATED, _NOT_EVALUATED

    def done(status: str, order: int | None = None):
        return status, order, observations + [
            _obs_text("near_match_scan", scan), _obs_text("author_guard", guard),
        ]

    matches = title_matches(cited_title, main_members)
    if len(matches) == 1:
        return done("present", matches[0])
    if matches or not closed:
        return done("inconclusive")
    key = text_key(cited_title)
    flat = key.replace(" ", "")
    tokens = key.split()
    variants = [text_key(v) for v in variant_titles]
    pool = [*(w.title for w in (*main_members, *union_rows, *stream_rows, *text_hits)), *variants]
    if any(v.replace(" ", "") == flat for v in variants):
        scan = "publisher_variant"
    else:
        scan = "near_match" if any(_near(key, flat, title) for title in pool) else "clear"
    cited = list(dict.fromkeys(s for s in (text_key(s) for s in cited_surnames) if s))
    if len(cited) < 2:
        guard = "insufficient_cited_authors"
    else:
        first, others = _tail(cited[0]), {_tail(s) for s in cited[1:]}
        shared = any(
            first in tails and others & tails
            for tails in ({_tail(surname(a)) for a in w.authors} for w in [*main_members, *union_rows])
        )
        guard = "shared_authors" if shared else "clear"
    title_ok = title_is_substantive(cited_title)
    # Only a "clear" scan can reach absence: "near_match" and "publisher_variant"
    # both block it, and a variant hit is never reported as present.
    if title_ok and scan == "clear" and guard == "clear":
        return done("absent")
    return done("inconclusive")
