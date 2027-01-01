# core/resolve/found_work_agreement.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether the work found for a nonexistent DOI agrees with the rest of the citation.

A truncated or mistyped DOI is an identifier error only when everything else the
citation says coincides with the work that was found; data that were not read, or
that the record does not carry, contradict nothing.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from difflib import SequenceMatcher

from core.parse.ranges import roman_in_arabic_digits

from .adjudication_declared_identifier import _reads_as_organisation
from .biblio_authors_status import _one_alphabetic_character_edit
from .biblio_values import _cited_full_authors, _cited_leading_authors
from .matching.authors import (
    _fold_author, _genuine_author_conflict, _name_family, _name_may_be_registered,
    _title_hit_shares_parsed_author,
)
from .matching.coordinate_occupant import TITLE_VARIANT_MIN_OVERLAP, may_be_same_title
from .matching.occupant_identity import journals_positively_equal
from .matching.titles import (
    _same_work_title_match, _title_pair_tokens, _titles_exactly_match, title_overlap,
)
from .venue_series import DIFFERENT, SAME, series_relation
from .word_lists import any_of, word_list

_ARTICLE_LOCATORS = frozenset({"elocator", "article_number"})
# A publisher's series says where a proceedings volume was printed, not which conference it is.
_BOOK_SERIES = re.compile(r"\blecture notes in\b", re.IGNORECASE)
_MEETING = re.compile(rf"\b(?:{any_of(word_list('venue_words', 'meeting_words_in_found_works'))})\b", re.IGNORECASE)
# Left out of an abbreviated name, like the English ones: "Rev Esp Cardiol".
_SMALL_WORDS = re.compile(
    rf"\b(?:(?:{any_of(word_list('venue_words', 'elided_words_in_journal_names'))})['\u2019]|"
    rf"(?:{any_of(word_list('venue_words', 'foreign_small_words_in_journal_names'))})\b|"
    r"(?-i:[eiy])\b)", re.IGNORECASE)  # a capital letter names a section: "Phys Rev E"
# "Pflügers Archiv - European Journal of Physiology", "Mutation Research/Genomics"
_SUBTITLE = re.compile(r"\s*[:=/]\s*|\s+[-\u2010-\u2015]\s+")
_SAME_FAMILY_RATIO = 0.7
_OTHER_AUTHORS = re.compile(r"(?:and\s+)?(?:et\.?\s+al\.?|others)", re.IGNORECASE)
_LETTERS = str.maketrans({"\u00e6": "ae", "\u00c6": "Ae", "\u00f8": "o", "\u00d8": "O", "\u0153": "oe",
                          "\u0142": "l", "\u00df": "ss"})
# "e12345", "eaat1234", "102345"; "S112", "L45" and "R45" are pages of a supplement or a letters section.
_ARTICLE_NUMBER = re.compile(r"(?![lrs]\d)[a-z]{1,5}\d+|\d{6,}")
_GIVEN_NAME = re.compile(r"\s\w\.\s*$")  # "Zachi I.", "Z. I."
_LATIN = re.compile(r"[a-z]", re.IGNORECASE)
_SEPARATORS = re.compile(r"[\s,;.&]+")
_TWO_LETTERS_FOR_ONE = re.compile(r"[aou]e|aa|dj")  # as in "Joergensen", "Aastroem", "Djordjevic"
_HOMONYM_NUMBER = re.compile(r"\s\d{4}\s*$")  # DBLP tells homonyms apart: "Wei Wang 0001"
_PREPRINT_SERVER = re.compile(
    r"\b(?:(?i:\w*rxiv|ssrn|preprints?|research square)|CoRR)\b")


def cited_work_contradictions(ref: dict, attempts: Iterable[dict]) -> list[str] | None:
    """Name the cited fields that the records under the cited title contradict.

    Empty when one of them agrees with the citation; None when no archive
    returned the cited title.

    A record that leaves a field unsaid does not agree on it when another
    record under the same title contradicts it.
    """
    records, contradicted = [], set()
    cited = ref.get("title")
    for attempt in attempts:
        if not isinstance(attempt, dict) or not isinstance(attempt.get("metadata_match"), dict):
            continue
        title = attempt.get("matched_title")
        if _same_work_title_match(cited, title) or _same_work_title_match(title, cited):
            match = attempt["metadata_match"]
            fields = set(found_work_contradictions(ref, attempt))
            records.append((fields, _confirmed_fields(ref, attempt, match)))
            # Another author's work, or one published elsewhere, says nothing
            # about the cited volume and pages.
            contradicted |= fields & {"author"} or fields & {"later authors"} | (
                fields if _may_be_the_cited_venue(match) else fields & {"container"})
    if not records:
        return None
    return min(
        (sorted(fields | contradicted - confirmed) for fields, confirmed in records), key=len)


def _may_be_the_cited_venue(match: dict) -> bool:
    rows = match.get("coordinate_comparisons") or ()
    return _at_the_cited_place(rows) or all(
        _container_agrees(row) is True for row in rows
        if isinstance(row, dict) and row.get("kind") == "container" and row.get("matched_value")
    )


def _confirmed_fields(ref: dict, found: dict, match: dict) -> set[str]:
    """The cited fields a record that contradicts nothing states as well."""
    confirmed = {
        row.get("kind") for row in match.get("coordinate_comparisons") or ()
        if isinstance(row, dict) and (
            row.get("status") == "match"
            or row.get("kind") == "container" and _container_agrees(row) is True
        )
    }
    if _at_the_cited_place(match.get("coordinate_comparisons") or ()):
        confirmed.add("container")
    if match.get("author_match"):
        confirmed.add("author")
        if not _unlisted(_cited_people(ref), _registered_people(found)):
            confirmed.add("later authors")
    later = _years_later(ref, match)
    if later is not None and abs(later) <= 1:
        confirmed.add("year")
    return confirmed


def registered_found_work(fallback: dict, attempts: Iterable[dict]) -> dict:
    """The DOI registry's own record of the work a search found, else what the search said."""
    for attempt in attempts:
        if (
            isinstance(attempt, dict)
            and str(attempt.get("via") or "").startswith("identifier_validation:")
            and isinstance(attempt.get("metadata_match"), dict)
            and _titles_exactly_match(attempt.get("matched_title"), fallback.get("matched_title"))
        ):
            return attempt
    return fallback


def found_work_contradictions(ref: dict, found: dict | None) -> list[str]:
    """Name the cited fields that the found record definitely contradicts."""
    match = (found or {}).get("metadata_match")
    if not isinstance(match, dict):
        return []
    rows = [row for row in match.get("coordinate_comparisons") or () if isinstance(row, dict)]
    # A record that names no publication venue, or a preprint server, may be the
    # preprint of the cited work, which came out later.
    published = not _PREPRINT_SERVER.search(str(match.get("matched_venue") or "")) and bool(
        match.get("matched_venue") or any(row.get("matched_value") for row in rows))
    # Without a title, the first author has to say that this is the cited work.
    venue_alone = _at_the_cited_place(rows) and bool(ref.get("title") or match.get("author_match"))
    fields = []
    if _title_differs(ref, found, match, rows):
        fields.append("title")
    if _author_differs(ref, found, match):
        fields.append("author")
    elif (match.get("author_match") or _first_author_exchanged(ref, found, match)) and (
            _names_another_author(ref, found)):
        fields.append("later authors")
    if _year_differs(ref, match, published):
        fields.append("year")
    fields += [
        str(row.get("kind")) for row in rows
        if row.get("status") == "mismatch"
        and not (row.get("kind") == "container" and (
            _container_agrees(row) is not False or venue_alone))
        and not _locates_the_same_article(row)
    ]
    misread = set() if ref.get("title") else _misread_without_title(match, rows)
    return [field for field in fields if field not in misread]


def _at_the_cited_place(rows: Iterable[dict]) -> bool:
    """Whether a record has the cited volume and pages, or first page.

    The name of its journal then never accuses alone: it may be translated,
    transliterated or shortened in a way that cannot be recognised.
    """
    agreed = {
        row.get("kind") for row in rows
        if isinstance(row, dict) and (row.get("status") == "match" or _is_the_first_page(row))}
    return "volume" in agreed and not agreed.isdisjoint(
        _ARTICLE_LOCATORS | {"article_page_range", "article_locator"})


def _is_the_first_page(row: dict) -> bool:
    """Whether a lone cited page opens the registered range: "49" and "49-58"."""
    first = re.split(r"[-\u2010-\u2015]", str(row.get("matched_value") or ""))[0]
    return (
        row.get("kind") == "article_locator"
        and first.strip().casefold() == str(row.get("cited_value") or "").strip().casefold())


def _locates_the_same_article(row: dict) -> bool:
    """Whether two unequal locators can still belong to one article."""
    kind = row.get("kind")
    cited, matched = (
        re.sub(r"[\u2010-\u2015]", "-", str(row.get(key) or "")).strip().casefold()
        for key in ("cited_value", "matched_value"))
    if kind in ("volume", "issue"):
        return _arabic(cited) == _arabic(matched)
    if re.fullmatch(r"e?\d+", cited) and cited.lstrip("e") == matched.lstrip("e"):
        return True  # "e12345" registered as page 12345
    if kind in _ARTICLE_LOCATORS:
        return "-" in matched  # an article number and a page range
    if kind == "article_locator":
        return _is_article_number(cited, matched)
    if kind not in ("article_page_range", "chapter_page_range"):
        return False
    return (
        _is_article_number(matched, cited)
        or matched.split(",")[0].strip() == cited.split(",")[0].strip()  # "49-58, 60"
    )


def _is_article_number(number: str, pages: str) -> bool:
    """Whether a number names the article that a page range measures.

    A journal without continuous pages numbers its articles and prints each of
    them from page 1; elsewhere bare digits are a first page.
    """
    return "-" in pages and (
        _ARTICLE_NUMBER.fullmatch(number) is not None
        or number.isdigit() and pages.startswith("1-"))


def _arabic(number: str) -> str:
    """A volume or issue number in Arabic digits, without its part: "27A", "1 Pt 2"."""
    return roman_in_arabic_digits(re.sub(r"(?<=\d)(?:[a-z]|\s*\(?(?:suppl|pt\b).*)$", "", number))


def _misread_without_title(match: dict, rows: list[dict]) -> set[str]:
    """Fields an entry whose title was not read may have got wrong.

    Its first author may be a word of the title, and its journal may have taken
    in the authors: neither misreading contradicts the record.
    """
    author = f" {_fold_author(match.get('matched_first_author'))} "
    swallowed = author.strip() and any(
        row.get("kind") == "container" and author in f" {_fold_author(row.get('cited_value'))} "
        for row in rows
    )
    return {"author", "container"} if swallowed else {"author"}


def _author_differs(ref: dict, found: dict, match: dict) -> bool:
    # A title too short to be scored still leaves the authors comparable.
    if not _genuine_author_conflict(
        {**match, "title_overlap": match.get("title_overlap") or 0.0}, title_equivalent=False,
    ):
        return False
    cited = str(ref.get("first_author") or match.get("cited_first_author") or "")
    if _reads_as_organisation(cited):
        return False  # a record may list the persons of a cited group
    if _title_hit_shares_parsed_author({"first_author": cited}, found):
        return False  # the same authors in another order
    if _GIVEN_NAME.search(str(match.get("matched_first_author") or "")):
        return False  # registered as the family name, it hides who the author is
    if _first_author_exchanged(ref, found, match):
        return False
    # A group registered as first author excludes nobody; the persons listed with it do.
    return not (
        _reads_as_organisation(str(match.get("matched_first_author") or ""))
        and _title_hit_shares_parsed_author(ref, found) is not False
    )


def issue_member_author_conflict(ref: dict, attestation: dict, match: dict | None) -> bool | None:
    """Whether the cited first author is none of the attested work's, whose first one is not printed.

    None when that cannot be told: the inventory lists no person, or the entry
    prints one bare word, which may be a group or misread.
    """
    listed = next((
        str(row.get("text_value") or "") for row in attestation.get("observations") or ()
        if isinstance(row, dict) and row.get("key") == "target_authors"), "")
    authors = [_HOMONYM_NUMBER.sub("", name).strip() for name in listed.split(";")]
    authors = [name for name in authors if _name_family(name) and not _reads_as_organisation(name)]
    if not authors or not isinstance(match, dict):
        return None
    people = _cited_people(ref)
    if not people:
        return False  # a group may stand for persons; a name guessed from the entry's head is nobody's
    # Parse may have read the wrong words as the first author: the entry itself
    # must not name the registered one outside its title.
    entry, title = str(ref.get("raw_entry") or ""), str(ref.get("title") or "")
    printed = _name_words(entry.replace(title, " ") if title else entry)
    family = _name_family(people[0])
    if (
        _name_words(_name_family(authors[0])) & printed
        # "P. Garc\u00eda" is Pablo Garc\u00eda Lorca, "Aditya R" is Aditya Ramesh
        or _name_words(family) & _name_words(" ".join(authors))
        or _may_be_one_person(f"{family},", authors[0])  # a later "Wang" says nothing of "Yang"
        or not _author_differs(ref, {"matched_authors": authors}, match)
    ):
        return False
    return True if len(people[0].replace(",", " ").split()) > 1 else None


def _name_words(text: str) -> set[str]:
    """The words of names, with one spelling for "J\u00f8rgensen" and "Joergensen"."""
    folded = _fold_author(_SEPARATORS.sub(" ", text).translate(_LETTERS))
    return {_TWO_LETTERS_FOR_ONE.sub(lambda m: m[0][0], word) for word in re.findall(r"[a-z]{2,}", folded)}


def _first_author_exchanged(ref: dict, found: dict, match: dict) -> bool:
    """Whether the record has the cited first author under the given name."""
    cited = str(ref.get("first_author") or match.get("cited_first_author") or "")
    names = [name for name in _cited_people(ref)[:1] if _name_family(name) == _name_family(cited)]
    registered = _registered_people(found) or [str(match.get("matched_first_author") or "")]
    return _registered_by_given_name((names or [cited])[0], registered[0])


def _names_another_author(ref: dict, found: dict) -> bool:
    """Whether the citation puts a later author the record does not list in place of one it does.

    Leaving out later authors contradicts nothing, and neither does a record
    that lists nobody else. When the citation leaves out one registered person
    and names several that the record does not, the record may be incomplete.
    The authors of one chapter are not those of the book cited whole.
    """
    if _titles_exactly_match(ref.get("title"), (found.get("metadata_match") or {}).get("matched_venue")):
        return False
    cited, registered = _cited_people(ref), _registered_people(found)
    swapped = {
        place for place, (name, row) in enumerate(zip(cited, registered))
        if _registered_by_given_name(name, row)
        and _unlisted([name], registered)
        and not any(_may_be_one_person(other, row) for other in cited)}
    cited, registered = (
        [name for place, name in enumerate(names) if place not in swapped] for names in (cited, registered))
    skipped = [row for row in registered if not any(_may_be_one_person(name, row) for name in cited)]
    unlisted = _unlisted(cited, registered)
    return bool(skipped and unlisted) and not len(skipped) == 1 < len(unlisted)


def _cited_people(ref: dict) -> list[str]:
    return _people(_cited_full_authors(ref) or _cited_leading_authors(ref) or ())


def _registered_people(found: dict) -> list[str]:
    rows = [row for row in found.get("matched_author_records") or () if isinstance(row, dict)]
    return _people(
        [", ".join(part for part in (row["family"], row.get("given")) if part and isinstance(part, str))
         for row in rows if row.get("family")]
        or found.get("matched_authors") or ())


def _people(names: Iterable[object]) -> list[str]:
    return [
        name for name in names
        if isinstance(name, str) and len(_name_family(name)) >= 2
        and not _OTHER_AUTHORS.fullmatch(name.strip()) and not _reads_as_organisation(name)]


def _unlisted(cited: list[str], registered: list[str]) -> list[str]:
    return [name for name in cited if not any(_may_be_one_person(name, row) for row in registered)]


def _may_be_one_person(cited: str, registered: str) -> bool:
    """Whether two names may be one person's, but for the order of its parts or its spelling.

    Folding drops letters such as "\u0131" and "\u0111", and another alphabet has several
    transcriptions ("Solovyov", "Soloviev"): families that are merely close are
    never two people here.
    """
    cited, registered = (name.translate(_LETTERS) for name in (cited, registered))
    family, other = _name_family(cited), _name_family(registered)
    return (
        _name_may_be_registered(cited, [other, _fold_author(registered)])
        or _one_alphabetic_character_edit(family, other)
        or SequenceMatcher(None, family, other, autojunk=False).ratio() >= _SAME_FAMILY_RATIO
    )


def _registered_by_given_name(cited: str, registered: str) -> bool:
    """Whether a record may have the cited person's given name as the family one.

    "Reck M" is then registered as "Martin, Reck", or as "Martin" by an archive
    that passes on the family names alone.
    """
    family = _name_family(cited)
    given = " ".join(word for word in _fold_author(cited.replace(",", " ")).split()
                     if word not in family.split())
    recorded, _, rest = registered.partition(",")
    if not family or not given or (
        _name_family(f"{rest},") != family if rest.strip()
        else len(recorded.split()) > 1 and not _GIVEN_NAME.search(recorded)  # a whole name
    ):
        return False
    first, name = given.split()[0], _fold_author(recorded).split()[:1]
    initials = len(first) <= 3 and re.search(rf"\b{first.upper()}\b", re.sub(r"[.-]", "", cited))
    return bool(name) and (name[0] == first or bool(initials) and name[0][0] == first[0])


def _container_agrees(row: dict) -> bool | None:
    """Whether a record names the cited venue; None when its name cannot tell."""
    cited, matched = (str(row.get(key) or "") for key in ("cited_value", "matched_value"))
    if not cited or not matched:
        return None
    relation = series_relation(cited, matched)
    if row.get("status") == "match" or relation == SAME:
        return True
    if _BOOK_SERIES.search(matched) or _PREPRINT_SERVER.search(matched):
        return None
    if row.get("status") != "mismatch":
        # Left open for an abbreviation of the registered name, or for any meeting.
        return None if _MEETING.search(f"{cited} {matched}") else True
    if _written_differently(cited, matched):
        return True
    if not all(any(map(_LATIN.search, _forms(name))) for name in (cited, matched)):
        return None  # a transliterated name: "Kardiologiia"
    # An acronym that cannot be expanded never accuses.
    return None if relation != DIFFERENT and _is_acronym(cited) else False


def _written_differently(cited: str, matched: str) -> bool:
    """Whether two names are one journal's, but for abbreviation, subtitle or qualifier."""
    if any(journals_positively_equal(name, other) for name in _forms(cited) for other in _forms(matched)):
        return True
    parts = [_SUBTITLE.split(name, maxsplit=1) for name in (cited, matched)]
    if len(parts[0]) == len(parts[1]):
        return False  # "Circulation: Heart Failure" is not "Circulation: Cardiovascular Imaging"
    # A subtitle alone is not the journal: "Genetics" is not "Neurology: Genetics".
    return _written_differently(parts[0][0], parts[1][0])


def _forms(name: str) -> set[str]:
    """The spellings of a venue name that an abbreviation may stand for."""
    name = re.sub(r"\([^)]*\)", " ", name).translate(_LETTERS)
    name = re.sub(r"^\s*An\b", "Ana", name)  # Anales, Anais: never the English article
    name = re.sub(r"(?<=\w)['\u2019](?=s\b)", "", name)  # "Graefe's Archive"
    name = re.sub(r"ae|oe", "e", name, flags=re.IGNORECASE)  # Anaesthesia, Anesthesia
    # "AJR Am J Roentgenol": the acronym comes before the name it stands for.
    acronym = re.match(r"\s*([A-Z])([A-Z])[A-Z]+\W+(?=\1\w*\W+\2)(.+)", name, re.IGNORECASE)
    names = {name, acronym[3]} if acronym and name.split()[0].isupper() else {name}
    return {
        _SMALL_WORDS.sub(" ", form)
        for one in names for form in (one, re.sub(r"(?<=\w)-(?=\w)", "", one))}


def _is_acronym(name: str) -> bool:
    words = [word for word in re.split(r"[\s'\u2019]+", name) if word and not word.isdigit()]
    return len(words) == 1 and 2 * sum(char.isupper() for char in words[0]) > len(words[0])


def _title_differs(ref: dict, found: dict, match: dict, rows: list[dict]) -> bool:
    cited, matched = ref.get("title"), found.get("matched_title")
    if not (isinstance(cited, str) and cited.strip() and isinstance(matched, str) and matched.strip()):
        return False
    if (match.get("title_overlap") or 0) >= TITLE_VARIANT_MIN_OVERLAP:
        return False
    if not all(_title_pair_tokens(cited, matched)) or may_be_same_title(cited, matched, title_overlap):
        return False
    # The same volume and pages identify a work cited under a translated title,
    # unless they are another journal's.
    agreed = {row.get("kind") for row in rows if row.get("status") == "match"}
    return not {"volume", "article_page_range"} <= agreed or any(
        row.get("kind") == "container" and _container_agrees(row) is False for row in rows)


def _year_differs(ref: dict, match: dict, published: bool) -> bool:
    if match.get("year_match") or match.get("year_mismatch_plausible"):
        return False
    if (ref.get("source_kind") or ref.get("source_type")) == "book_like":
        return False  # another edition or printing
    later = _years_later(ref, match)
    return later is not None and (later < -1 or (later > 1 and published))


def _years_later(ref: dict, match: dict) -> int | None:
    """How many years after the record the citation dates the work."""
    try:
        return int(ref["year"]) - int(match["matched_year"])
    except (KeyError, TypeError, ValueError):
        return None
