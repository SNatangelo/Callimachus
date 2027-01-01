#!/usr/bin/env python3
# core/resolve/adjudication_declared_identifier.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a citation denotes the exact record of its declared PMID or ISBN.

The DOI adapters read Crossref's own title context. A PMID or ISBN result
carries only ``matched_*`` fields, so this adapter builds the same explicit
record from them and applies the provider-neutral cores of
``adjudication_declared_record``. It answers only for the exact declared
record (Europe PMC with the PMID confirmed, the catalog ISBN lookup); a title
search hit or a PubMed-only record carries too little to judge and yields None,
leaving the legacy title-overlap flag in force.
"""

from __future__ import annotations

import re

from .adjudication_declared_record import (
    record_authors_contradict, record_contradicts_citation, short_title_uncorroborated,
)
from .adjudication_declared_title import _byline_names_only_record_authors
from .adjudication_doi import (
    _ENTRY_HEAD_DATE_WORDS, _GROUP_NAME, _crossref_container_names, _declared_book_doi_of_cited_part,
    _declared_doi_record_closes_entry, _normalized_doi, _parsed_author_names, _source_doi_consistent,
)
from .matching.authors import _FAMILY_PARTICLES
from .matching.entry_closure import entry_prints_no_title
from .word_lists import any_of, word_list

AGREES = "agrees"
CONTRADICTED = "contradicted"
UNCORROBORATED = "uncorroborated"
# Carried on the downgraded result when no predicate verdict exists and the
# legacy title-overlap flag alone downgraded it.
LEGACY_MISMATCH = "legacy_mismatch"
# Only these make the declared PMID/ISBN positively another work; an
# uncorroborated record is silence, never an accusation.
OTHER_WORK_VERDICTS = frozenset({CONTRADICTED, LEGACY_MISMATCH})
# A declared arXiv DOI whose certified published version the cited
# title names as another work.  It is never an accusation (the certificate
# holds only for an entry that prints no DOI); it bars a found work under
# another DOI from recovering it, as for any DOI of another work.
ARXIV_RELATION_OTHER_WORK = "arxiv_relation_other_work"
# ``identity_basis`` of the attempt that read the cited publisher page and found
# a completely different work there: the link is the citation's identifier.
CITED_PAGE_OTHER_WORK = "cited_page_of_another_work"

_IDENTIFIER_LABELS = frozenset({
    "pmid", "pubmed", "pmc", "pmcid", "medline", "isbn", "isbn10", "isbn13",
})
_AGREEING_COORDINATE_KINDS = frozenset({
    "volume", "issue", "article_page_range", "elocator", "article_number", "article_locator",
})
_CATALOG_VIAS = frozenset({"openlibrary", "googlebooks"})
# A catalog name that reads as an organisation: a corporate word, or "of"/"for"
# in a name of three or more words ("Committee on Cancer" is caught by the word).
_ORGANISATION_WORD = re.compile(
    rf"\b(?:{any_of(word_list('author_words', 'organisation_words'))})\b", re.IGNORECASE)
_ORGANISATION_PREPOSITION = re.compile(r"\b(?:of|for)\b", re.IGNORECASE)


def _digits(value: object) -> str:
    return re.sub(r"[^0-9Xx]", "", str(value or "")).upper()


def declared_pmid_within_one_edit(declared: object, corrected: object) -> bool:
    """Whether two distinct PMIDs differ by one typo, as ``_doi_within_one_edit``
    does for DOIs."""
    first, second = str(declared or "").strip(), str(corrected or "").strip()
    return first.isdigit() and second.isdigit() and within_one_edit(first, second)


def within_one_edit(first: str, second: str) -> bool:
    """Whether two distinct texts differ by one typo (substitution, insertion,
    deletion or adjacent transposition)."""
    if first == second:
        return False
    if abs(len(first) - len(second)) > 1:
        return False
    if len(first) == len(second):
        diffs = [i for i, (a, b) in enumerate(zip(first, second)) if a != b]
        return len(diffs) == 1 or (
            len(diffs) == 2 and diffs[1] == diffs[0] + 1
            and first[diffs[0]] == second[diffs[1]] and first[diffs[1]] == second[diffs[0]]
        )
    shorter, longer = sorted((first, second), key=len)
    index = next((i for i, (a, b) in enumerate(zip(shorter, longer)) if a != b), len(shorter))
    return shorter[index:] == longer[index + 1:]


def cited_page_other_work(ref: dict, attempts: list[dict] | None) -> dict | None:
    """Return the other work a venue route read on the cited publisher page."""
    url = str(ref.get("url") or "")
    return next((
        {"title": attempt["matched_title"], "via": attempt.get("via"), "source_grounded": True}
        for attempt in attempts or ()
        if isinstance(attempt, dict) and attempt.get("status") == "unverified"
        and attempt.get("identity_basis") == CITED_PAGE_OTHER_WORK
        and attempt.get("record_id") and re.search(rf"//{re.escape(attempt['record_id'])}[./]", url)
        and isinstance(attempt.get("matched_title"), str) and attempt["matched_title"].strip()
    ), None)


def _reads_as_organisation(name: str) -> bool:
    return bool(
        _GROUP_NAME.search(name) or _ORGANISATION_WORD.search(name)
        or (_ORGANISATION_PREPOSITION.search(name) and len(name.split()) >= 3)
    )


def _catalog_author_rows(result: dict) -> list[dict]:
    """Author rows of a catalog record.

    A catalog prints "Given Family" in no reliable order ("Liu Cixin"), carries
    generational suffixes ("Martin Luther King Jr.") and corporate names, so no
    family is derived from the last word. A personal name stands whole as its
    own comparable family (``_name_may_be_registered`` reads it in any order,
    with suffixes and acronyms), a "Family, Given" name carries its printed
    family, and an organisation carries none: it cannot exclude a cited person.
    """
    names = [row.get("name") for row in result.get("matched_author_records") or ()
             if isinstance(row, dict)] or list(result.get("matched_authors") or ())
    rows = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            continue
        row = {"name": name}
        if _reads_as_organisation(name):
            pass
        elif "," in name:
            from .matching.authors import _name_family
            row["family"] = _name_family(name)
        else:
            row["family"] = name
        rows.append(row)
    return rows


def _without_particles(words: list[str]) -> str:
    """The family words after their leading particles, joined: "van der waals" -> "waals"."""
    start = 0
    while start < len(words) - 1 and words[start] in _FAMILY_PARTICLES:
        start += 1
    return "".join(words[start:])


def _name_readings(name: str) -> list[tuple[str, list[str]]]:
    """``(family, given words)`` readings of one catalog personal name.

    "Family, Given" has one reading. A "Given Family" name of unknown order is
    read with its family as any whole-word suffix ("Guido van Rossum" gives
    "rossum" and "van rossum") or any whole-word prefix ("Liu Cixin"), never a
    fragment of a word. Leading particles are dropped from every family.
    """
    from .matching.authors import _NAME_SUFFIXES, _fold_author
    if "," in name:
        family, given = name.split(",", 1)
        return [(_without_particles(re.findall(r"[a-z]+", _fold_author(family))),
                 re.findall(r"[a-z]+", _fold_author(given)))]
    words = [w for w in re.findall(r"[a-z]+", _fold_author(name)) if w not in _NAME_SUFFIXES]
    if len(words) < 2:
        return [(words[0], [])] if words else []
    readings = [(_without_particles(words[i:]), words[:i]) for i in range(1, len(words))]
    readings += [(_without_particles(words[:i]), words[i:]) for i in range(1, len(words))]
    return readings


def _cited_is_catalog_name(cited: str, catalog: str) -> bool:
    """Whether one cited author is one catalog personal author, by whole folded words.

    The cited family, whole and without its leading particles, must equal a
    whole-word prefix or suffix of the catalog name (or its printed family),
    never a fragment of a word, and the cited initial, when printed, must be
    the initial of the name's given part: "Paul R" is not "Paul Graham".
    """
    from .matching.authors import _NAME_SUFFIXES, _fold_author, _name_family
    family_words = re.findall(r"[a-z]+", _name_family(cited))
    family = _without_particles(family_words)
    if "," in cited:
        given_text = cited.split(",", 1)[1]
    else:
        given_text = " ".join(w for w in cited.split() if _fold_author(w) not in set(family_words))
    given = [w for w in re.findall(r"[a-z]+", _fold_author(given_text)) if w not in _NAME_SUFFIXES]
    return any(
        family == registered and (not given or not registered_given
                                  or given[0][0] == registered_given[0][0])
        for registered, registered_given in _name_readings(catalog)
    )


def _cited_is_organisation_acronym(cited: str, organisation: str) -> bool:
    """Whether a cited author is the acronym of an organisation ("APA", "WHO")."""
    from .matching.authors import _fold_author, _is_author_acronym, _name_family
    family = _name_family(cited)
    return len(family) >= 3 and _is_author_acronym(family, _fold_author(organisation))


def _without_catalog_initials(head: str, names: list[str]) -> str:
    """The entry head without joined initials ("RA", "R.A.") that are a named author's own.

    The head reader takes "RA" for a name. The letters must open the given names of
    a catalog author whose family is printed right beside them: "Fisher ZQ" and
    "Yates RA" keep theirs, and are refused.
    """
    from .matching.authors import _fold_author
    readings = [reading for name in names for reading in _name_readings(name)]

    def own(match: re.Match) -> str:
        letters = _fold_author(match.group()).replace(" ", "")
        before = "".join(re.findall(r"[a-z]+", _fold_author(head[:match.start()])))
        after = "".join(re.findall(r"[a-z]+", _fold_author(head[match.end():])))
        return " " if any(
            family and "".join(word[0] for word in given).startswith(letters)
            and (before.endswith(family) or after.startswith(family))
            for family, given in readings
        ) else match.group()

    return re.sub(r"(?<![^\W_])(?:[A-Z]\.?){2,4}(?![^\W_])", own, head)


def _isbn_byline_matches(ref: dict, rows: list[dict]) -> bool:
    """Whether the entry's byline names only the catalog record's authors.

    Whole folded words only: a given name never stands as a family and no
    fragment of a word counts ("Ma J" is not Thomas Baldwin). Without parsed
    authors the entry head is read, and each initial printed in it, alone or
    joined ("RA"), must be an initial of a catalog name.
    """
    from .matching.authors import _fold_author
    from .adjudication_declared_title import _entry_head_names_only_record_authors
    names = [row["name"] for row in rows if isinstance(row.get("name"), str)]
    people = [row["name"] for row in rows if isinstance(row.get("name"), str) and row.get("family")]
    organisations = [row["name"] for row in rows
                     if isinstance(row.get("name"), str) and not row.get("family")]
    cited = _parsed_author_names(ref)
    if cited:
        return bool(names) and all(
            any(_cited_is_catalog_name(person, name) for name in people)
            or any(_cited_is_organisation_acronym(person, name) for name in organisations)
            for person in cited)
    title, raw = ref.get("title"), ref.get("raw_entry")
    if not names or not isinstance(title, str) or not title.strip() or not isinstance(raw, str):
        return False
    head_rows = [{"family": family, "name": name}
                 for name in names for family, _ in _name_readings(name)]
    start = raw.casefold().find(title.casefold())
    if start > 0:
        head = _without_catalog_initials(raw[:start], names)
        raw, start = head + raw[start:], len(head)
    initials = {word[0] for name in names for word in re.findall(r"[a-z]+", _fold_author(name))}
    printed = re.findall(r"(?<![^\W\d_])([^\W\d_])(?![^\W\d_])", _fold_author(raw[:max(start, 0)]))
    return all(letter in initials for letter in printed) and (
        _entry_head_names_only_record_authors(raw, title, head_rows))


def _own_byline(ref: dict, record: dict) -> bool:
    """Whether the entry's byline is the exact declared record's own byline."""
    if record["kind"] == "isbn":
        return _isbn_byline_matches(ref, record["authors"])
    if _byline_names_only_record_authors(ref, ref.get("raw_entry") or "", record["authors"]):
        return True
    from .biblio_author_names import _author_name_equivalent
    names = _parsed_author_names(ref)  # "Mueller H" is Müller, Hans
    return bool(names) and all(
        any(_author_name_equivalent(name, row) is True for row in record["authors"])
        for name in names
    )


def declared_identifier_record(ref: dict, result: dict) -> dict | None:
    """The exact declared PMID/ISBN record as an explicit record, else None."""
    if ref.get("doi") or not isinstance(result, dict) or result.get("status") != "resolved":
        return None
    pmid, isbn = str(ref.get("pmid") or "").strip(), _digits(ref.get("isbn"))
    if pmid and not ref.get("isbn"):
        if result.get("via") != "europepmc" or str(result.get("pmid") or "").strip() != pmid:
            return None
        if result.get("resolution_basis") == "metadata_search":
            return None
        rows = [row for row in result.get("matched_author_records") or () if isinstance(row, dict)]
        kind = "pmid"
    elif isbn and not pmid:
        if result.get("via") not in _CATALOG_VIAS or result.get("resolution_basis"):
            return None
        rows = _catalog_author_rows(result)
        kind = "isbn"
    else:
        return None
    titles = [result.get("matched_title")]
    titles.extend(row.get("title") for row in result.get("matched_title_aliases") or ()
                  if isinstance(row, dict))
    titles = [title for title in titles if isinstance(title, str) and title.strip()]
    if not titles or not rows and result.get("matched_year") is None:
        return None
    return {
        "kind": kind, "titles": titles, "authors": rows,
        "year": result.get("matched_year"),
        "containers": [result.get("_library_venue"), result.get("matched_venue"),
                       result.get("matched_journal_abbrev")],
        "volume": result.get("matched_volume"), "issue": result.get("matched_issue"),
        "page": result.get("matched_page"), "work_type": result.get("work_type"),
    }


def _declared_doi_record(ref: dict, target: dict) -> dict | None:
    """The exact Crossref record of the declared DOI as an explicit record, else None.

    A chapter cited with its own book's DOI is not that record, and an entry
    the record closes has nothing left to compare.
    """
    context = target.get("_selected_crossref_title_context")
    doi = _normalized_doi(ref.get("doi"))
    if (
        not doi or target.get("status") not in {"resolved", "identifier_mismatch"}
        or target.get("via") not in {"crossref", "crossref+doi.org"}
        or not isinstance(context, dict) or context.get("provider") != "crossref"
        or _normalized_doi(context.get("record_id")) != doi
        or not isinstance(context.get("scoring_message"), dict)
        or _source_doi_consistent(ref) is not True
        or _declared_book_doi_of_cited_part(ref, target) is not None
        or _declared_doi_record_closes_entry(ref, target)
    ):
        return None
    authors = context["scoring_message"].get("author")
    return {
        "kind": "doi", "authors": [row for row in authors or () if isinstance(row, dict)],
        "year": target.get("matched_year"),
        "containers": _crossref_container_names(target, context),
        "volume": target.get("matched_volume"), "issue": target.get("matched_issue"),
        "page": target.get("matched_page"),
    }


def declared_doi_title_translated(ref: dict, target: dict) -> bool:
    """Whether the entry is the declared DOI's work cited under a translated title.

    A title in another language does not make the DOI the one of another work when
    the byline, the year, the container and every other cited coordinate, one at
    least, are the record's, and the entry prints journal and volume; one not read
    field by field prints its pages too. The container may also be a word-by-word
    abbreviation the general comparison leaves open:
    "Zh Nevrol Psikhiatr" is "Zhurnal nevrologii i psikhiatrii", whose "i" (and)
    abbreviations omit. One word is no such abbreviation: "Nature" is not
    "Naturwissenschaften". A different title in the record's own language, or in a
    language that cannot be told, stays a conflict.
    """
    from .evidence.title_language import title_is_probable_translation
    from .matching.occupant_identity import journals_positively_equal
    record = _declared_doi_record(ref, target)
    if record is None or not record["authors"] or not _own_byline(ref, record):
        return False
    # Styles without a reader of their own ("Title. Journal. 2002, 152:373-8.")
    # give journal and volume only as coordinates: a lone article number beside
    # them would be too little.
    printed = {row.get("kind"): row.get("raw_value") for row in ref.get("cited_coordinates") or ()
               if isinstance(row, dict) and row.get("normalized_value")}
    parsed = ref.get("bibliographic_parse")
    fields = (parsed.get("fields") if isinstance(parsed, dict) else None) or {}
    journal = (fields.get("journal") or {}).get("value") or printed.get("container")
    if not journal or not (fields.get("volume") or printed.get("volume")):
        return False
    if not (fields.get("journal") and fields.get("volume")) and not printed.get("article_page_range"):
        return False
    cited_year, year = str(ref.get("year") or ""), str(record["year"] or "")
    container, others = _coordinate_statuses(ref, record)
    if cited_year != year or set(others) != {"match"}:
        return False
    if container != "match":
        journal = str(journal).replace(" i ", " ")
        if len(journal.split()) < 2 or not any(
                isinstance(name, str) and journals_positively_equal(journal, name.replace(" i ", " "))
                for name in record["containers"]):
            return False
    try:
        return title_is_probable_translation(ref, target)
    except RuntimeError:  # a detector failure decides nothing, so it grants no rescue
        return False


def _byline_may_be_registered(ref: dict, record: dict) -> bool:
    """Whether a cited author may be a registered one, or a group stands for the authors.

    A person cited beside a group is still compared. A registered group has no
    given name: William H. Press is a person.
    """
    from .biblio_author_names import _author_name_equivalent
    rows = record["authors"]
    persons = [name for name in _parsed_author_names(ref) if not _reads_as_organisation(name)]
    return not persons or any(
        _author_name_equivalent(name, row) is not False for name in persons for row in rows
    ) or any(
        not row.get("given")
        and _reads_as_organisation(str(row.get("name") or row.get("family") or ""))
        for row in rows
    )


def declared_record_author_refutation(ref: dict, result: dict) -> dict | None:
    """The author error of a citation identified by its declared DOI, PMID or ISBN.

    The identifier and the title still denote the record, so authors that are
    all absent from it are a wrong field, never a clean citation. The
    editors of a book never contradict the author of a chapter in it.
    """
    record = declared_identifier_record(ref, result) or _declared_doi_record(ref, result)
    if (
        record is None or _own_byline(ref, record)
        or _book_title_printed_as_container(ref, record)
        or not record_authors_contradict(ref, record["authors"])
        or _byline_may_be_registered(ref, record)
    ):
        return None
    first = record["authors"][0]
    return {
        "kind": "author_mismatch", "field": "author",
        "cited_value": _parsed_author_names(ref)[0],
        "observed_value": first.get("family") or first.get("name"),
        "source": str(result.get("via")),
        "basis": f"the record of the declared {record['kind'].upper()} lists none of the cited authors",
    }


def _entry_explained_by_record(ref: dict, record: dict) -> bool:
    """Whether every word of the entry is the identifier, a label, or the record's own metadata.

    A bare "PMID: n" entry is explained trivially: it names nothing to contradict.
    """
    from .matching.entry_closure import _LINKS, _initials, _tokens
    raw = ref.get("raw_entry")
    if not isinstance(raw, str):
        return False
    if record["kind"] == "pmid":
        raw = re.sub(rf"\b{re.escape(str(ref.get('pmid')).strip())}\b", " ", raw)
    else:
        digits = _digits(ref.get("isbn"))
        raw = re.sub(r"[-\s]?".join(map(re.escape, digits)), " ", raw, flags=re.IGNORECASE)
    allowed = set(_IDENTIFIER_LABELS) | set(_ENTRY_HEAD_DATE_WORDS) | {"et", "al", "and", "vol", "no", "pp", "p"}
    initials: set[str] = set()
    for row in record["authors"]:
        allowed.update(_tokens(row.get("family")))
        allowed.update(_tokens(row.get("given")))
        allowed.update(_tokens(row.get("name")))
        initials.add(_initials(row.get("given")))
    for field in ("year", "volume", "issue", "page"):
        allowed.update(_tokens(record.get(field)))
    for name in record["containers"]:
        allowed.update(_tokens(name))
    page = _tokens(record.get("page"))
    page_end = page[-1] if len(page) > 1 and page[-1].isdigit() else None
    tokens = _tokens(_LINKS.sub(" ", raw))
    return all(
        token in allowed or token in initials or (len(token) == 1 and token.isalpha())
        or bool(page_end and token.isdigit() and len(token) < len(page_end)
                and page_end.endswith(token))
        for token in tokens
    )


def _coordinate_statuses(ref: dict, record: dict) -> tuple[str | None, list[str]]:
    """How the cited container, and each cited volume, issue and locator, compares."""
    from .matching.coordinates import _cited_coordinate_comparisons
    message = {"volume": record["volume"], "issue": record["issue"], "page": record["page"]}
    others = [str(row.get("status")) for row in _cited_coordinate_comparisons(ref, message)
              if row.get("kind") in _AGREEING_COORDINATE_KINDS]
    names = [name for name in record["containers"] if isinstance(name, str) and name.strip()]
    container = {"cited_coordinates": [row for row in ref.get("cited_coordinates") or ()
                                       if isinstance(row, dict) and row.get("kind") == "container"]}
    statuses = {
        row.get("status") for name in names
        for row in _cited_coordinate_comparisons(container, {"container-title": [name]})
    }
    # One of the record's names for its journal is enough to agree.
    return "match" if "match" in statuses else next(iter(statuses), None), others


def _agreeing_coordinates(ref: dict, record: dict) -> int:
    container, others = _coordinate_statuses(ref, record)
    cited_year, year = str(ref.get("year") or ""), str(record.get("year") or "")
    return (int(container == "match") + others.count("match")
            + int(cited_year.isdigit() and cited_year == year))


def _own_byline_and_coordinates(ref: dict, record: dict) -> bool:
    """Own byline plus agreeing coordinates: two for an article; for a book, whose
    catalog record has no volume, issue or pages, the agreeing year suffices."""
    needed = 1 if record["kind"] == "isbn" else 2
    return (
        _own_byline(ref, record) and _agreeing_coordinates(ref, record) >= needed
    )


def _book_title_printed_as_container(ref: dict, record: dict) -> bool:
    """A chapter cited with its book's ISBN prints the book's title apart from its own."""
    from .matching.titles import _title_key, _title_pair_tokens
    cited_title, raw = ref.get("title"), ref.get("raw_entry")
    if record["kind"] != "isbn" or not isinstance(cited_title, str) or not cited_title.strip() \
            or not isinstance(raw, str):
        return False
    for title in record["titles"]:
        main = title.split(":", 1)[0]
        key = _title_key(main)
        if (
            key and len(_title_pair_tokens(main, main)[0]) >= 2
            and f" {key} " in f" {_title_key(raw)} "
            and f" {key} " not in f" {_title_key(cited_title)} "
        ):
            return True
    return False


# What the parser reads as the title of an entry that prints none: its opening
# byline, its journal with the volume, or the label of its identifier.
_BYLINE_AS_TITLE_RE = re.compile(
    r"(?:[^\W\d_][\w'’-]+(?: [^\W\d_][\w'’-]+){0,2},? [A-ZΑ-ΩЁА-Я]{1,3}(?:, |$))+")
_IDENTIFIER_AS_TITLE_RE = re.compile(r"(?:PMID|ISBN)\b[\s:\dXx-]*", re.IGNORECASE)
_VOLUME_ISSUE_PAGE_RE = re.compile(r"[^\d,]+,? \d+ ?\(\d+\), ?\w*\d[\w–-]*")
_JOURNAL_VOLUME_RE = re.compile(r"[^\d,]+ \d+")
_PAGE_YEAR_RE = re.compile(r", ?\w*\d[\w–-]* ?\(\d{4}\)")


def _prints_a_title(ref: dict, record: dict) -> bool:
    """Whether the parsed title is one, not another part of a titleless entry."""
    from .matching.entry_closure import _CONNECTIVES, _tokens
    title, raw = ref.get("title"), str(ref.get("raw_entry") or "").strip()
    if not isinstance(title, str) or not title.strip():
        return False
    title = title.strip()
    if _IDENTIFIER_AS_TITLE_RE.fullmatch(title) or _VOLUME_ISSUE_PAGE_RE.fullmatch(title):
        return False
    before, found, after = raw.partition(title)
    if found and _JOURNAL_VOLUME_RE.fullmatch(title) and _PAGE_YEAR_RE.match(after):
        return False
    if found and not before and not _parsed_author_names(ref) and _BYLINE_AS_TITLE_RE.fullmatch(title):
        return False
    # The record's own names and container, however the parser cut them. Words in
    # another script cannot be compared with them, so they never count as a title:
    # they may be the journal's own name.
    names = [value for row in record["authors"] for value in row.values() if isinstance(value, str)]
    known = _CONNECTIVES.union(*(_tokens(value) for value in (*names, *record["containers"])))
    return any(
        len(token) > 1 and not token.isdigit() and token not in known for token in _tokens(title)
    )


def declared_identifier_verdict(ref: dict, result: dict, overlap: float | None) -> str | None:
    """Agrees / contradicted / uncorroborated, or None when the legacy rule stands.

    Rules in order: a chapter cited with its book's ISBN agrees; the DOI
    contradiction core (parsed authors, or two coordinates), which leaves a
    titleless entry only unconfirmed; a titleless entry wholly explained by the record agrees; a short cited residue against a
    comparable record title needs the record's own byline or two agreeing
    coordinates; a title mismatch is overridden only by that byline plus two
    coordinates (a translated title); a short record title leaves the cited one
    unconfirmed unless it is the record's own, and a titleless entry unconfirmed
    without that byline or two agreeing coordinates.
    """
    record = declared_identifier_record(ref, result)
    if record is None:
        return None
    from .matching.titles import (
        TITLE_MIN_TOKENS, TITLE_MISMATCH_MAX, TITLE_WARN_MAX, _title_pair_tokens,
    )
    if _book_title_printed_as_container(ref, record):
        return AGREES

    def contradicted_by(authors: list[dict]) -> bool:
        return record_contradicts_citation(
            ref, record_titles=record["titles"], record_authors=authors,
            record_year=record["year"], containers=record["containers"],
            volume=record["volume"], issue=record["issue"], page=record["page"],
        )

    # An entry that prints no title offers none to contradict: its authors and
    # coordinates leave the record unconfirmed, never another work.
    titled = _prints_a_title(ref, record)
    if contradicted_by(record["authors"]):
        return CONTRADICTED if titled else UNCORROBORATED
    if record_authors_contradict(ref, record["authors"]) and entry_prints_no_title(
        ref.get("raw_entry"), _parsed_author_names(ref), record["containers"],
        (record["year"], record["volume"], record["issue"], record["page"]),
    ):
        return UNCORROBORATED
    if _entry_explained_by_record(ref, record):
        return AGREES
    comparable = any(len(_title_pair_tokens(t, t)[0]) >= TITLE_MIN_TOKENS for t in record["titles"])
    if not comparable:
        # Nothing cited can be compared with so short a title: an entry that
        # prints none must point at the record in some other way.
        if not titled and not _own_byline(ref, record) and _agreeing_coordinates(ref, record) < 2:
            return UNCORROBORATED
        return UNCORROBORATED if short_title_uncorroborated(
            ref, record_titles=record["titles"], record_authors=record["authors"],
            work_type=record["work_type"], own_byline=_own_byline(ref, record),
        ) else None
    cited = ref.get("title")
    cited_short = isinstance(cited, str) and bool(cited.strip()) and (
        len(_title_pair_tokens(cited, cited)[0]) < TITLE_MIN_TOKENS
    )
    if cited_short and (overlap is None or overlap < TITLE_WARN_MAX):
        if _own_byline(ref, record) or _agreeing_coordinates(ref, record) >= 2:
            return AGREES
        return UNCORROBORATED
    if overlap is not None and overlap < TITLE_MISMATCH_MAX:
        if _own_byline_and_coordinates(ref, record):
            return AGREES
        return CONTRADICTED if titled else UNCORROBORATED
    return None
