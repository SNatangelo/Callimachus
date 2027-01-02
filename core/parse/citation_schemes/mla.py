#!/usr/bin/env python3
# core/parse/citation_schemes/mla.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""MLA author-page citation scheme.

MLA names a source in text by its author and a page locator, and no year —
``(Morrison 42)``, ``(Viji and Girdhar 63)``, or narratively "as Morrison writes
(42)".  The sources are an alphabetical Works Cited list, and the in-text citation
carries nothing to match on but the author's surname: the year the entry prints is not
repeated in text.  So the join keys on surname alone.

Two works by one author are told apart in text by a short title —
``(Pun, "Neo-Slave Narratives" 18)`` — matched against the entry's own title.  A bare
``(Pun 18)`` against two Pun entries has nothing to choose by and is surfaced as
ambiguous, never guessed.

The whole scheme rests on the page/year distinction: a trailing number in [1500, 2099]
is a *year*, so ``(Smith 2020)`` is an author-year citation and is not read here — which
is what keeps an author-year manuscript from being mis-routed to this scheme.
"""

from __future__ import annotations

import importlib
import re
import unicodedata

try:
    from core.parse.citation_schemes._numeric_guards import enumeration_starts
except ImportError:
    from citation_schemes._numeric_guards import enumeration_starts  # type: ignore[no-redef]
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

NAME = "mla"

# A page locator, never a year: MLA repeats no year in text, and a four-digit number in
# the publication-year range is exactly how an author-year citation ends.  Excluding it
# is what separates "(Morrison 42)" from "(Smith 2020)".
_PAGE_MAX = 1499


def _resolve_parse_module():
    try:
        return importlib.import_module("core.parse.parse_manuscript")
    except ImportError:
        return importlib.import_module("parse_manuscript")


def _resolve_authoryear_module():
    try:
        return importlib.import_module("core.parse.authoryear")
    except ImportError:
        return importlib.import_module("authoryear")


_NAME = r"[A-ZÀ-Þ][A-Za-zÀ-ÿ'’\-]+"
# An author part: one surname, "X and Y", or "X et al." — the shapes MLA opens a
# citation with.  Only the first surname keys the citation (as everywhere in this
# project), the co-author narrows an ambiguous pair.
_AUTHORS = _NAME + r"(?:\s+(?:and|&)\s+" + _NAME + r"|\s+et\s+al\.?)?"
# Parenthetical: "(Author[, short title] Page[-Page])".
_PAREN_CITE = re.compile(
    r"\(\s*(?P<authors>" + _AUTHORS + r")"
    r"(?P<title>\s*,\s*[^)]{2,70}?)?"
    r"\s+(?P<page>\d{1,4})(?:\s*[\-–—]\s*\d{1,4})?\s*\)"
)
# Narrative: "Author('s) … (Page)" — the author sits just before a parenthesised page.
_NARR_CITE = re.compile(
    r"(?P<authors>" + _AUTHORS + r")(?:’s|'s)?\s+"
    r"\(\s*(?P<page>\d{1,4})(?:\s*[\-–—]\s*\d{1,4})?\s*\)"
)
# "(Figure 3)" and "(Chapter 5)" have the shape of an author-page cite; the lead word is a
# locator noun, not a surname.  Kept here so the scheme does not depend on the shared list.
_STOP_LEAD = frozenset(word_list("mla_words", "not_author_before_page"))
_QUOTES = "\"'“”‘’«»`"
# A leading article does not make a title: "(Morrison, Bluest Eye 42)" cites "The Bluest Eye".
_LEAD_ARTICLE = re.compile(
    rf"^(?:{any_of(word_list('mla_words', 'articles'))})\s+(?=\S)")


def _fold(text: str) -> str:
    """Accents folded away, as the co-author key is (ay._surname_key): "Muñoz" in the
    entry is "munoz" in the marker's key."""
    return "".join(c for c in unicodedata.normalize("NFD", text)
                   if not unicodedata.combining(c))


def _first_surname(authors: str, ay) -> str:
    return ay._surname_key(re.split(r"\s+(?:and|&|et)\s+", authors.strip())[0])


def _coauthor(authors: str, ay) -> str | None:
    parts = re.split(r"\s+and\s+|\s+&\s+", authors.strip())
    return ay._surname_key(parts[1]) if len(parts) > 1 else None


def _title_key(text: str) -> str:
    """A title for comparison: quotes and punctuation dropped, case and spacing folded.
    MLA closes a quoted title with the period inside the quotes ("Reading the Archive."),
    which the short title in the marker does not carry."""
    t = re.sub(r"[^\w]+", " ", text.lower().translate({ord(c): " " for c in _QUOTES}))
    return t.replace("_", " ").strip()


def _entry_titles(raw_entry: str, ay) -> list[str]:
    """Normalised candidate titles of an entry: each quoted span and each sentence-like
    segment, so a short title is compared with where a title starts."""
    ent = ay._norm(raw_entry)
    segs = re.findall(r"[\"“«]([^\"”»]+)[\"”»]", ent)
    segs += re.split(r"(?<=[.?!])\s+", ent)
    return [k for k in (_title_key(x) for x in segs) if k]


def _short_title_matches(short_title: str, raw_entry: str, ay) -> bool:
    key = _LEAD_ARTICLE.sub("", _title_key(short_title))
    if not key:
        return False
    titles = (_LEAD_ARTICLE.sub("", t) for t in _entry_titles(raw_entry, ay))
    return any(t == key or t.startswith(key + " ") for t in titles)


def _author_block(raw_entry: str, ay) -> str:
    """The entry's author part: before the first quote, or the first full stop that
    follows a word (not an initial or "Dr.").  Whole entry when neither is found."""
    ent = ay._norm(raw_entry)
    m = re.search(r"[\"“«*_]|(?<=[a-z]{2})\.\s", ent)
    return _fold(ent[:m.start()] if m and m.start() else ent)


def _index(references, ay) -> dict:
    idx: dict[str, list] = {}
    for r in references:
        sur = r.get("ay_surname")
        if sur:
            idx.setdefault(sur, []).append(r)
    return idx


# A page parenthetical standing alone, the author named earlier in the sentence:
# "Viji and Girdhar read loss as a structuring absence (63)", "As Morrison writes, the past
# is never past (88)".
_PAGE_ONLY = re.compile(r"\(\s*(?P<page>\d{1,4})(?:\s*[\-–—]\s*\d{1,4})?\s*\)")
_NAMES_IN_PROSE = re.compile(
    r"(?<![\w’'\-])(?P<authors>" + _NAME + r"(?:\s+(?:and|&)\s+" + _NAME + r")?)(?![\w’\-])")
# A name is an author that is not in the Works Cited only where the sentence reads it as
# one — "As Fakeman writes", "Fakeman argues"; any other capitalised word is no orphan.
_SAYS = f"(?:{any_of(word_list('mla_words', 'verbs_of_saying'))})"
# The perfect reads the same: "as Fakeman has shown" names Fakeman as the page's author.
_HAS_SAID = rf"(?:has|have|had)\s+(?:{any_of(word_list('mla_words', 'participles_of_saying'))})"
_READ_AS_AUTHOR = re.compile(
    r"\bAs\s+(?P<a>" + _NAME + r"(?:\s+(?:and|&)\s+" + _NAME + r")?)\b"
    r"|(?<![\w’'\-])(?P<b>" + _NAME + r"(?:\s+(?:and|&)\s+" + _NAME + r")?)\s+"
    r"(?:" + _SAYS + r"|" + _HAS_SAID + r")\b")


# Capitalised only because a sentence opens with it: "She writes", "It shows" name no author.
_PRONOUNS = frozenset(word_list("mla_words", "pronouns"))
_POSSESSIVE = re.compile(r"['’]s?$")
# A common word that opens a sentence — "Critics argue", "Readers say" — is no author: the
# subject is a class of people, not a name.  Singular and plural, as the surname key folds them.
_COMMON_SUBJECTS = frozenset(word_list("mla_words", "common_subjects"))
# A possessive names someone of the author's — and the page is theirs — only before a
# person noun ("Morrison's critics", "Morrison's early editor", "Morrison's narrator"),
# which may follow up to two further words of any kind ("Morrison's most hostile critics",
# "Morrison's many white critics").  The list of person nouns is CLOSED: a suffix test
# (-er, -or) would take "major", "shorter", "gender", "career" and "color" for people.
# The scan stops at a work noun, a preposition, a verb or "that": "Morrison's later novels",
# "Morrison's depiction of Sethe", "Morrison's claim that …" name the author.
_PERSON_NOUNS = frozenset(word_list("mla_words", "person_nouns"))
# An adjective between a person noun and the reader it introduces ("Morrison's early
# biographer Viji notes"): _appositive_reader.
_ADJECTIVE_SUFFIX = re.compile(r"(?:est|ous|ive|ful|ish|al|ic)$")
_ADJECTIVES = frozenset(word_list("mla_words", "adjectives"))
_WORK_NOUNS = frozenset(word_list("mla_words", "work_nouns"))
# Words that end the run of modifiers: prepositions, conjunctions, auxiliaries, articles.
_SCAN_STOP = frozenset(word_list("mla_words", "words_that_end_the_search"))
_NEXT_WORD = re.compile(r"\s+([A-Za-zÀ-ÿ]+)")
_SCAN_WORDS = 3


def _is_person_noun(word: str) -> bool:
    w = word.lower()
    return w in _PERSON_NOUNS or (w.endswith("s") and w[:-1] in _PERSON_NOUNS)


def _is_adjective(word: str) -> bool:
    w = word.lower()
    return w in _ADJECTIVES or (bool(_ADJECTIVE_SUFFIX.search(w)) and not _is_person_noun(w))


def _is_scan_stop(word: str) -> bool:
    w = word.lower()
    stem = w[:-1] if w.endswith("s") else w
    return (w in _SCAN_STOP or w in _WORK_NOUNS or stem in _WORK_NOUNS
            or re.fullmatch(_SAYS, w) is not None)


def _possessive_names_people(prefix: str, end: int) -> bool:
    """A person noun stands within the three words after a possessive.  A capitalised
    modifier is scanned past ("Morrison's American readers"): when a title is followed by
    a person noun ("Morrison's Beloved readers") the page is suppressed, which is recorded,
    rather than bound to a name that may not be its author."""
    pos = end
    for _ in range(_SCAN_WORDS):
        nxt = _NEXT_WORD.match(prefix, pos)
        if not nxt:
            return False
        word = nxt.group(1)
        if word[0].isupper():
            pos = nxt.end()
            continue
        if _is_person_noun(word):
            return True
        if _is_scan_stop(word):
            return False
        pos = nxt.end()
    return False


def _prose_names(prefix: str, idx: dict, ay):
    """({surname: as written}, {surname}) — the Works Cited surnames named in *prefix*, and
    those of them named only as a possessive of people ("Morrison's critics"), which names
    the critics' page, not Morrison's.  "Morrison's Beloved" or "Morrison's novel" is the
    author's own work: the name counts as named."""
    found, possessive = {}, set()
    for nm in _NAMES_IN_PROSE.finditer(prefix):
        raw = nm.group("authors")
        sur = _first_surname(_POSSESSIVE.sub("", raw), ay)
        if sur in idx and sur not in _STOP_LEAD and sur not in ay.stop_names():
            if _POSSESSIVE.search(raw) and _possessive_names_people(prefix, nm.end()):
                possessive.add(sur)
            else:
                found.setdefault(sur, _POSSESSIVE.sub("", raw))
    return found, possessive - set(found)


_CLAUSE_BREAK = re.compile(r";|\b(?:but|while|whereas|although|yet)\b", re.IGNORECASE)
# "…, and as Bloom argues": an "as" right before a later reader opens a second clause.
_AS_BEFORE = re.compile(r"\bas\s+$", re.IGNORECASE)
_POSSESSIVE_BEFORE = re.compile(r"(?<![\w’'\-])(" + _NAME + r")['’]s?\s+$")


def _reader(prefix: str, ay, idx=None):
    """The author the sentence reads as writing ("As X writes", "X argues"), as written —
    the last one before the page; a pronoun, a locator noun, a stop name, a common word
    ("Critics argue") or the title right after a Works Cited possessive ("Morrison's
    Beloved shows") is none.  The FIRST reader governs, though, when it is a Works Cited
    surname and no later reader is — and every later reader sits inside its that-clause,
    with no clause break between: "Morrison writes that Sethe says …" is Morrison's page,
    the character is not a rival author; "Morrison argues …, but as Bloom writes …" names
    a second author, and the page is left ambiguous."""
    readers = []
    for rm in _READ_AS_AUTHOR.finditer(prefix):
        grp = "a" if rm.group("a") else "b"
        cand = rm.group(grp)
        sur = _first_surname(cand, ay)
        poss = _POSSESSIVE_BEFORE.search(prefix[:rm.start(grp)])
        if poss and idx and _first_surname(poss.group(1), ay) in idx:
            continue
        if (sur and sur not in _STOP_LEAD and sur not in _PRONOUNS
                and sur not in _COMMON_SUBJECTS and sur not in ay.stop_names()):
            readers.append((cand, sur, rm.start(grp), rm.end(grp)))
    if not readers:
        return None
    first, last = readers[0], readers[-1]
    if (idx and first[1] in idx
            and all(r[1] == first[1] or r[1] not in idx for r in readers)
            and not any(_CLAUSE_BREAK.search(prefix[first[3]:r[2]])
                        or _AS_BEFORE.search(prefix[first[3]:r[2]]) for r in readers[1:]
                        if r[1] != first[1])):
        return first[0]
    return last[0]


def _appositive_reader(prefix: str, possessive: set, reader, ay, idx) -> bool:
    """"Morrison's biographer Viji notes that …": the person noun after a possessive is
    followed by the Works Cited reader it introduces — "Morrison's early biographer Viji
    notes" — so the page is that reader's."""
    if not reader or _first_surname(reader, ay) not in idx or not possessive:
        return False
    def introduces(tail: str) -> bool:
        mt = re.match(r"\s+([a-zà-ÿ]+)(?:\s+([a-zà-ÿ]+))?\s+" + re.escape(reader) + r"\b", tail)
        return bool(mt) and (mt.group(2) is None or _is_adjective(mt.group(1)))
    return any(
        _first_surname(_POSSESSIVE.sub("", nm.group("authors")), ay) in possessive
        and introduces(prefix[nm.end("authors"):])
        for nm in _NAMES_IN_PROSE.finditer(prefix))


def _late_narrative(text: str, idx: dict, ay, spans: list, suppressed: list) -> list:
    """Page-only parentheticals whose author is named earlier in the sentence.

    The author is who the sentence reads as writing ("As X writes", "X argues") when it
    says so, else the ONE Works Cited surname the earlier words carry.  Never guessed:
    a reader other than the surname the list carries ("Smith reads Morrison … (41)"),
    two different Works Cited authors, or a possessive ("Morrison's critics … (63)")
    leave no way to choose, and the page is recorded as suppressed with its candidates;
    so is a consecutive "(1) … (2)" enumeration, which is no citation.  A name the list
    lacks makes an orphan only where the sentence reads it as an author ("As Fakeman
    writes"); with no Works Cited at all nothing is read, as before."""
    out = []
    if not idx:
        return out
    enum_starts = enumeration_starts(text)

    def suppress(m, reason, candidates=None):
        entry = {"marker_raw": m.group(0), "reason": reason}
        if candidates:
            entry["candidates"] = sorted(candidates)
        suppressed.append(entry)

    for m in _PAGE_ONLY.finditer(text):
        page = int(m.group("page"))
        if page > _PAGE_MAX or page == 0:
            continue
        if any(s < m.end() and m.start() < e for s, e in spans):
            continue
        prefix = text[:m.start()]
        found, possessive = _prose_names(prefix, idx, ay)
        reader = _reader(prefix, ay, idx)
        if m.start() in enum_starts:
            # An enumeration item is no page; recorded where an author stood before it.
            if found or possessive or reader:
                suppress(m, "enumeration", set(found) | possessive)
            continue
        reader_sur = _first_surname(reader, ay) if reader else None
        if possessive and _appositive_reader(prefix, possessive, reader, ay, idx):
            possessive = set()
        if possessive:
            suppress(m, "mla_page_possessive_author", set(found) | possessive)
            continue
        if reader is not None:
            if set(found) - {reader_sur}:
                suppress(m, "mla_page_author_ambiguous", set(found) | {reader_sur})
                continue
            authors = reader
        elif len(found) > 1:
            suppress(m, "mla_page_author_ambiguous", found)
            continue
        elif found:
            authors = next(iter(found.values()))
        else:
            continue
        spans.append((m.start(), m.end()))
        out.append({
            "marker_raw": m.group(0), "surname": _first_surname(authors, ay),
            "coauthor": _coauthor(authors, ay), "short_title": "", "page": page,
            "span": (m.start(), m.end()),
        })
    return out


def _find_cites(sentence: str, ay, idx=None, late=False, suppressed=None):
    """Every MLA author-page citation in a sentence, as dicts
    {marker_raw, surname, coauthor, short_title, page, span}.

    A locator noun ("Figure", "Page") is no author — unless the Works Cited carries an
    entry under that surname ("Page, Scott E."), which *idx* says."""
    idx = idx or {}
    text = ay.detection_text(sentence)
    out, spans = [], []
    for rx, kind in ((_PAREN_CITE, "paren"), (_NARR_CITE, "narr")):
        for m in rx.finditer(text):
            page = int(m.group("page"))
            if page > _PAGE_MAX or page == 0:
                continue
            if any(s < m.end() and m.start() < e for s, e in spans):
                continue
            sur = _first_surname(m.group("authors"), ay)
            if not sur or (sur in _STOP_LEAD and sur not in idx) or sur in ay.stop_names():
                continue
            spans.append((m.start(), m.end()))
            out.append({
                "marker_raw": m.group(0).strip(),
                "surname": sur,
                "coauthor": _coauthor(m.group("authors"), ay),
                "short_title": (m.groupdict().get("title") or "").strip(" ,").lower(),
                "page": page,
                "span": (m.start(), m.end()),
            })
    if late:
        out += _late_narrative(text, idx, ay, spans, suppressed if suppressed is not None else [])
    out.sort(key=lambda c: c["span"][0])
    return out


def _match(cite, idx, ay):
    """('unique', ref) | ('ambiguous', [ref…]) | ('orphan', [])."""
    group = idx.get(cite["surname"], [])
    if not group:
        return "orphan", []
    if len(group) == 1:
        # The surname picked one entry, but a co-author the marker names and the entry's
        # authors do not carry means it may be another work of that first author: surface
        # it for confirmation rather than bind silently.  "et al." names nobody, so it
        # contradicts nothing.
        co = cite.get("coauthor")
        if co and not ay._entry_has_surname(
                _author_block(group[0].get("raw_entry", ""), ay), co):
            return "ambiguous", group
        return "unique", group[0]
    # Two+ works by one author: a short title in the marker, matched against the entry;
    # else a co-author named in the marker, present in exactly one entry.
    if cite.get("short_title"):
        st = cite["short_title"]
        narrowed = [r for r in group
                    if _short_title_matches(st, r.get("raw_entry", ""), ay)]
        if len(narrowed) == 1:
            return "unique", narrowed[0]
    if cite.get("coauthor"):
        narrowed = [r for r in group
                    if ay._entry_has_surname(_fold(r.get("raw_entry", "")), cite["coauthor"])]
        if len(narrowed) == 1:
            return "unique", narrowed[0]
    return "ambiguous", group


def detect(body: str, sentences: list[str], references: list[dict]) -> float:
    """How many in-text author-page citations name a surname the Works Cited carries.

    Zero for numeric and author-year manuscripts: a numeric marker has no author, and an
    author-year citation ends in a year, which the page guard rejects."""
    del body
    ay = _resolve_authoryear_module()
    idx = _index(references, ay)
    if not idx:
        return 0.0
    n = 0
    for sent in sentences:
        for cite in _find_cites(sent, ay, idx):
            if cite["surname"] in idx:
                n += 1
    return float(n)


def build(sentences, references, window, manuscript_id, fmt=None, link_layer=None,
          boilerplate_refs=None):
    del fmt, link_layer, boilerplate_refs
    parse_mod = _resolve_parse_module()
    ay = _resolve_authoryear_module()
    idx = _index(references, ay)
    claims, citations, rows = [], [], []
    ambiguities, orphans, suppressed = [], [], []
    for i, sent in enumerate(sentences):
        n_suppressed = len(suppressed)
        cites = _find_cites(sent, ay, idx, late=True, suppressed=suppressed)
        for entry in suppressed[n_suppressed:]:
            entry["sentence_index"] = i + 1
        rows.append((i + 1, len(cites), parse_mod._display(sent)))
        if not cites:
            continue
        # Each citation scopes its own sentence fragment (mirrors the other schemes'
        # per-group claim), so distinct sources become distinct claims.
        spans = [c["span"] for c in cites]
        det = ay.detection_text(sent)
        frags, split = parse_mod._fragment_texts(det, spans)
        for group_index, (cite, frag) in enumerate(zip(cites, frags)):
            kind, res = _match(cite, idx, ay)
            if kind == "unique":
                row = {"ref_id": res["id"], "ref_number": res["ref_number"]}
                matched = [res["ref_number"]]
            elif kind == "ambiguous":
                row = {"ref_id": None, "ref_number": None,
                       "marker_raw": cite["marker_raw"],
                       "candidate_ref_ids": [r["id"] for r in res]}
                matched = []
                ambiguities.append({
                    "marker_raw": cite["marker_raw"], "surname": cite["surname"],
                    "candidates": [{"ref_number": r["ref_number"],
                                    "raw_entry": r["raw_entry"][:160]} for r in res]})
            else:
                row = {"ref_id": None, "ref_number": None,
                       "marker_raw": cite["marker_raw"], "candidate_ref_ids": []}
                matched = []
                orphans.append({"marker_raw": cite["marker_raw"],
                                "surname": cite["surname"], "year": None})
            claim = parse_mod._new_claim(
                manuscript_id, sentences, i, window, cite["marker_raw"], matched,
                False, sentence_text=frag if split else None,
                scope="sentence_fragment" if split else "sentence",
                marker_group_index=group_index,
                marker_group_count=len(cites))
            claims.append(claim)
            row["claim_id"] = claim["id"]
            citations.append(row)
            if kind == "ambiguous":
                ambiguities[-1]["claim_id"] = claim["id"]
            elif kind == "orphan":
                orphans[-1]["claim_id"] = claim["id"]
    return claims, citations, rows, {"ambiguities": ambiguities, "orphans": orphans,
                                     "suppressed_markers": suppressed, "missegmented_recovered": []}
