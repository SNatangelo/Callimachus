# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report the venue registered for the exact selected edition of a cited DOI."""

from html import unescape
from datetime import date
import re

from core.resolve.evidence import proceedings_venue
from core.resolve.matching.coordinates import (
    _CONTAINER_SERIES_MARKERS,
    _container_ordered_prefix_abbreviation,
    _coordinate_comparison_value,
    _source_spanned_coordinate,
)
from core.selected_metadata_receipt import (
    selected_metadata_receipt_matches,
    validate_selected_metadata_receipt,
)
from core.shared.ordinal_words import ordinal_words_to_digits
from core.shared.venue_series_contract import SCOPE as _SCOPE, SERIES as _SERIES
from ..word_lists import word_list


REASON = "registered_doi_venue_name_differs"
YEAR_REASON = "registered_doi_publication_year_differs"
_PUBLICATION_DATE_FIELDS = ("published", "published-print", "published-online")
_INITIALISM = re.compile(r"\s*\(([A-Z][A-Z0-9-]{1,12})\)\s*$")
_DOTTED_ABBREVIATION_WORD = re.compile(r"\b[A-Za-z]{1,6}\.(?=\s|$)")
_UNEXPANDED = re.compile(r"\b[A-Z][A-Z0-9]{1,10}\b|\b[A-Za-z]{1,6}\.(?=\s|$)")
_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*(?:\s+[^<>]*)?\s*/?>")
_DOTTED_ABBREVIATION_CHAIN = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,6}\.){2,}(?![A-Za-z0-9])")
_PRESENTATION = frozenset(word_list("venue_words", "small_words_in_registered_venues"))
_VENUE_CLASS_WORDS = frozenset(
    _PRESENTATION | _CONTAINER_SERIES_MARKERS | set(word_list("venue_words", "venue_kind_words"))
)


def _name(value: str) -> str:
    return _coordinate_comparison_value("container", value)


def _exact_text(value: str) -> str:
    return " ".join(unescape(value).casefold().split())


def _title_text(value: str) -> str | None:
    """Render closed presentational title markup without discarding content."""
    text = unescape(value)
    # Inline superscripts/subscripts can be indented in a Crossref deposit.
    # Retain every character of the index rather than dropping the annotation.
    text = re.sub(
        r"(?:[ \t]*\r?\n[ \t]*)?<(sup|sub)>\s*([\w+−-]+)\s*</\1>"
        r"(?:[ \t]*\r?\n[ \t]*(?=[-‐‑‒–—―]))?", r"\2", text, flags=re.I,
    )
    stack: list[str] = []
    pieces: list[str] = []
    for part in re.split(r"(<[^>]*>)", text):
        if not part.startswith("<"):
            if re.search(r"</?[A-Za-z]", part):
                return None
            pieces.append(part)
            continue
        if not re.match(r"</?[A-Za-z]", part):
            pieces.append(part)
            continue
        tag = re.fullmatch(r"<(/?)(i|em|b|strong)>", part, re.I)
        if tag is None:
            return None
        name = tag[2].casefold()
        if tag[1]:
            if not stack or stack.pop() != name:
                return None
        else:
            stack.append(name)
    return None if stack else _exact_text("".join(pieces))


def _titles_equal(left: str, right: str) -> bool:
    if not isinstance(left, str) or not left.strip() or not isinstance(right, str) or not right.strip():
        return False
    if _exact_text(left) == _exact_text(right) and not re.search(
        r"</?[A-Za-z][\w:-]*(?:\s[^<>]*)?>|</?(?:sup|sub|i|em|b|strong)\b", left, re.I,
    ):
        return True
    rendered = _title_text(left)
    return rendered is not None and rendered == _title_text(right)


def _doi_key(value: object) -> str:
    if not isinstance(value, str):
        return ""
    key = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.I)
    if not re.fullmatch(r"10\.\d{4,9}/[^\s<>\x00-\x1f]+", key, re.I):
        return ""
    return key.casefold()


def crossref_doi_venue_context(
    message: object, *, requested_doi: object, response_sha256: str | None = None,
) -> dict | None:
    """Retain only the bibliographic part of a direct, exact Crossref response."""
    if not isinstance(message, dict):
        return None
    doi = _doi_key(message.get("DOI"))
    if not doi or doi != _doi_key(requested_doi):
        return None
    fields = (
        "DOI", "title", "subtitle", "author", "type", "publisher", "container-title",
        "short-container-title", "event", "published-print", "published-online",
        "published", "issued",
    )
    context = {"record_id": doi, "work": {field: message[field] for field in fields if field in message}}
    if isinstance(response_sha256, str) and re.fullmatch(r"[a-f0-9]{64}", response_sha256):
        context["response_sha256"] = response_sha256
    return context


def _names_equal(left: list[str], right: list[str]) -> bool:
    return [_exact_text(value) for value in left] == [_exact_text(value) for value in right] or (
        proceedings_venue._author_lists_compatible(left, right)
    )


def _complete_names(value: object) -> list[str] | None:
    if not isinstance(value, (list, tuple)) or not value:
        return None
    if any(not isinstance(name, str) or not name.strip() for name in value):
        return None
    return list(value)


def _verified_advisory_parse(ref: dict, raw: str) -> dict | None:
    native = proceedings_venue._verified_native_parse(ref, raw)
    if native is not None:
        return native
    # Native TeX Parse already emits these two source-spanned literal fields
    # for a closed proceedings entry without identifiers. The generic-text
    # reader cannot recreate them from rendered prose; verify the full closed
    # rendering as well as the unchanged generic reader fields instead.
    from core.parse.reference_readers import validate_parse

    supplied = ref.get("bibliographic_parse")
    if not isinstance(supplied, dict) or not validate_parse(supplied, raw):
        return None
    fields = supplied.get("fields") or {}
    authors, venue = fields.get("authors"), fields.get("booktitle")
    if (not isinstance(authors, dict) or authors.get("rule") != "bibtex-literal-authors"
            or not isinstance(venue, dict) or venue.get("rule") != "bibtex-literal-booktitle"
            or not _complete_names(authors.get("value")) or not isinstance(venue.get("value"), str)):
        return None
    base = {**supplied, "fields": {k: v for k, v in fields.items() if k not in {"authors", "booktitle"}}}
    native = proceedings_venue._verified_native_parse({**ref, "bibliographic_parse": base}, raw)
    if native is None or native.get("reader") != "generic-text" or set(native["fields"]) != {"title", "year"}:
        return None
    title, year = native["fields"]["title"]["value"], native["fields"]["year"]["value"]
    rendered = f"{' and '.join(authors['value'])}. {title}. {venue['value']}. {year}."
    if raw != rendered:
        return None
    expected_authors = []
    offset = 0
    for author in authors["value"]:
        expected_authors.append({"start": offset, "end": offset + len(author), "raw_value": author})
        offset += len(author) + len(" and ")
    venue_start = len(" and ".join(authors["value"])) + len(". ") + len(title) + len(". ")
    expected_venue = [{"start": venue_start, "end": venue_start + len(venue["value"]), "raw_value": venue["value"]}]
    return supplied if authors.get("spans") == expected_authors and venue.get("spans") == expected_venue else None


def _explicit_bibliography(ref: dict) -> tuple[str, str, list[str], str] | None:
    raw = ref.get("raw_entry")
    if not isinstance(raw, str):
        return None
    literal_authors = None
    if proceedings_venue._BIBTEX_TYPE.match(raw):
        fields = proceedings_venue._read_closed_bibtex_fields(raw)
        if not fields or len({"booktitle", "journal"} & fields.keys()) != 1:
            return None
        cited = proceedings_venue._literal(fields, "booktitle" if "booktitle" in fields else "journal")
        title = proceedings_venue._literal(fields, "title")
        byline = proceedings_venue._literal(fields, "author")
        authors = proceedings_venue._bibtex_authors(byline) if byline else None
        if authors is None and byline and not proceedings_venue._AUTHOR_PLACEHOLDER.search(byline):
            authors = _complete_names(byline.split(" and "))
        declared_doi = proceedings_venue._literal(fields, "doi")
        doi = _doi_key(declared_doi)
    else:
        parse = _verified_advisory_parse(ref, raw)
        if not parse or parse["status"] != "parsed":
            return None
        fields = parse["fields"]
        cited = (fields.get("journal") or fields.get("booktitle") or {}).get("value")
        container = _source_spanned_coordinate(ref, "container", raw)
        if container is not None:
            spanned = raw[slice(*container)]
            if cited is not None and (not isinstance(cited, str) or _name(cited) != _name(spanned)):
                return None
            cited = spanned
        title = (fields.get("title") or {}).get("value")
        authors = _complete_names((fields.get("authors") or {}).get("value"))
        declared_doi = (fields.get("doi") or {}).get("value")
        doi = _doi_key(declared_doi)
        from core.parse.reference_readers import (
            literal_bibtex_cited_authors,
            literal_bibtex_cited_venue,
        )

        literal_venue = literal_bibtex_cited_venue(parse, raw)
        literal_authors = literal_bibtex_cited_authors(parse, raw)
        if literal_venue is not None:
            if cited is not None and _name(cited) != _name(literal_venue):
                return None
            cited = literal_venue
        if authors is None:
            authors = literal_authors
    ref_authors = _complete_names(ref.get("authors"))
    if ref_authors is None and not ref.get("authors"):
        ref_authors = literal_authors
    ref_title = ref.get("title")
    if (not isinstance(cited, str) or not _name(cited) or not isinstance(title, str)
            or not isinstance(ref_title, str) or _exact_text(title) != _exact_text(ref_title)
            or not authors or not ref_authors or not _names_equal(authors, ref_authors)
            or (declared_doi not in (None, "") and not doi)
            or (ref.get("doi") not in (None, "") and not _doi_key(ref.get("doi")))
            or doi != _doi_key(ref.get("doi"))):
        return None
    if any(ref.get(key) and (not isinstance(ref[key], str) or _name(ref[key]) != _name(cited))
           for key in ("venue", "journal", "booktitle")):
        return None
    return cited, title, authors, doi


def _edition_tokens(label: str) -> list[str]:
    return [
        word for word in _name(label).split()
        if word not in _PRESENTATION and not re.fullmatch(r"(?:19|20)\d{2}", word)
    ]


_SERIES_NAMES = tuple(frozenset(tuple(_edition_tokens(label)) for label in family) for family in _SERIES)


def _shares_series(cited: str, variants: set[str]) -> bool:
    cited_tokens = tuple(_edition_tokens(cited))
    variant_tokens = {tuple(_edition_tokens(value)) for value in variants}
    return any(cited_tokens in family and variant_tokens & family for family in _SERIES_NAMES)


def _different_registered_series(cited: str, canonical: str, variants: set[str]) -> bool:
    """Distinguish an exact official acronym from a corroborated other series."""
    stated = {i for i, family in enumerate(_SERIES) if cited == family[0]}
    registered = tuple(_edition_tokens(canonical))
    if len(stated) != 1 or len(registered) < 2:
        return False
    primary = {i for i, names in enumerate(_SERIES_NAMES) if registered in names}
    tokens = {tuple(_edition_tokens(value)) for value in variants}
    observed = {i for i, names in enumerate(_SERIES_NAMES) if tokens & names}
    if len(primary) != 1 or primary != observed or not stated.isdisjoint(primary):
        return False
    # An unfamiliar event or short name can identify a different series,
    # even when the primary label names a known container.
    stem = tuple(_edition_tokens(_INITIALISM.sub("", canonical)))
    return tokens <= _SERIES_NAMES[next(iter(primary))] | {stem}


def _possible_alias(cited: str, canonical: str, variants: set[str], short_names: set[str]) -> bool:
    def acronym_key(value: str) -> str:
        return re.sub(r"[^A-Za-z0-9]", "", unescape(value)).casefold()

    cited_words = _edition_tokens(cited)
    if any(acronym_key(cited) == acronym_key(short) for short in short_names):
        return True
    if len(cited_words) < 2:
        return not _different_registered_series(cited, canonical, variants)
    for variant in variants:
        words = _edition_tokens(variant)
        if (cited_words == words or _container_ordered_prefix_abbreviation(cited_words, words)
                or _aligned_initial_abbreviation(cited_words, words)):
            return True
        # "Thirty-Second" reads as "32nd", and "Second" is no part of "Twenty-Second".
        short, long = sorted(map(ordinal_words_to_digits, (cited_words, words)), key=len)
        if len(short) >= 2 and any(long[i:i + len(short)] == short for i in range(len(long) - len(short) + 1)):
            return True
    if _venue_has_opaque_fragment(cited):
        if _different_registered_series(cited, canonical, variants):
            return False
        cited_words_core = _venue_lexical_words(cited)
        cited_core = set(cited_words_core)
        primary_words_core = _venue_lexical_words(canonical)
        primary_core = set(primary_words_core)
        if (not cited_core or not primary_core
                or _venue_has_dotted_abbreviation(canonical)):
            return True
        series_variants = {
            " ".join(word for word in _edition_tokens(value) if not re.search(r"\d", word))
            for value in variants
        }
        if cited_words_core and _shares_series(" ".join(cited_words_core), series_variants):
            return True
        # A complete primary name is required above. Other recorded names
        # can preserve uncertainty, but cannot supply that missing proof.
        for variant in variants:
            registered_words = _venue_lexical_words(variant)
            if (_venue_cores_overlap(cited_core, set(registered_words))
                    or _venue_initialism_overlap(cited, variant, cited_words_core, registered_words)):
                return True
    return False


def _venue_decoded_text(value: str) -> str | None:
    decoded = unescape(value)
    return None if unescape(decoded) != decoded else decoded


def _venue_has_opaque_fragment(value: str) -> bool:
    text = _venue_decoded_text(value)
    return text is None or bool(
        _UNEXPANDED.search(text) or _DOTTED_ABBREVIATION_CHAIN.search(text)
    )


def _venue_plain_text(value: str) -> str | None:
    text = _venue_decoded_text(value)
    if text is None:
        return None
    text = _HTML_TAG.sub(" ", text)
    return None if "<" in text or ">" in text else text


def _venue_has_dotted_abbreviation(value: str) -> bool:
    text = _venue_plain_text(value)
    if text is None:
        return True
    return bool(_DOTTED_ABBREVIATION_WORD.search(text) or _DOTTED_ABBREVIATION_CHAIN.search(text))


def _venue_lexical_words(value: str) -> list[str]:
    """Keep ordered spelled venue terms, excluding opaque and generic fragments."""
    text = _venue_plain_text(value)
    if text is None:
        return []
    text = _DOTTED_ABBREVIATION_CHAIN.sub(" ", text)
    text = _UNEXPANDED.sub(" ", text)
    return [
        word for word in _edition_tokens(text)
        if word not in _VENUE_CLASS_WORDS and len(word) > 1 and not re.search(r"\d", word)
    ]


def _venue_initialism_overlap(
    cited: str, registered_name: str, cited_words: list[str], registered_words: list[str],
) -> bool:
    def initialisms(value: str) -> set[str]:
        text = _venue_plain_text(value)
        if text is None:
            return set()
        return {
            match.group()
            for match in _UNEXPANDED.finditer(text)
            if match.group().isalpha() and match.group().isupper()
        }

    def expands_to_run(initialism: str, words: list[str]) -> bool:
        width = len(initialism)
        return any(
            all(word.isalpha() for word in words[start:start + width])
            and "".join(word[0].upper() for word in words[start:start + width]) == initialism
            for start in range(len(words) - width + 1)
        )

    return (
        any(expands_to_run(initialism, registered_words) for initialism in initialisms(cited))
        or any(expands_to_run(initialism, cited_words) for initialism in initialisms(registered_name))
    )


def _venue_cores_overlap(cited: set[str], registered: set[str]) -> bool:
    """Treat any shared full/prefix term as uncertainty, never as identity."""
    for cited_word in cited:
        for registered_word in registered:
            shorter, longer = sorted((cited_word, registered_word), key=len)
            if shorter == longer or (
                len(shorter) >= 3 and shorter.isalpha() and longer.isalpha()
                and longer.startswith(shorter)
            ):
                return True
    return False


def _aligned_initial_abbreviation(left: list[str], right: list[str]) -> bool:
    """Preserve an ordered abbreviation with an unpunctuated initial ("Am J Epidemiol")."""
    if len(left) != len(right) or len(left) < 2:
        return False
    has_initial = False
    for cited, registered in zip(left, right):
        if cited == registered:
            continue
        short, long = sorted((cited, registered), key=len)
        if not (short.isalpha() and long.isalpha() and long.startswith(short)):
            return False
        has_initial |= len(short) == 1
    return has_initial


def _registered_names(canonical: str, aliases: list, event: dict) -> tuple[set[str], set[str]]:
    short_names = {value for value in (*aliases, event.get("acronym")) if isinstance(value, str) and value.strip()}
    variants = {canonical, *short_names}
    event_name = event.get("name")
    if isinstance(event_name, str) and event_name.strip():
        variants.add(event_name)
    for value in tuple(variants):
        match = _INITIALISM.search(value)
        if match:
            short_names.add(match[1])
            variants.add(value[:match.start()].strip())
    return variants | short_names, short_names


def _event_number_comparison_names(canonical: str, variants: set[str], event: dict):
    """Ignore an explicitly attested event-number suffix for series comparison."""
    number = event.get("number")
    if (not isinstance(number, str) or not re.fullmatch(r"[1-9]\d*", number)
            or not isinstance(event.get("name"), str)
            or _name(event["name"]) != _name(canonical)):
        return canonical, variants
    suffix = re.compile(r"\s+" + re.escape(number) + r"\s*$")
    stem = suffix.sub("", canonical)
    if stem == canonical or not stem.strip():
        return canonical, variants
    return stem, {suffix.sub("", value) if _name(value) == _name(canonical) else value for value in variants}


def _byline_matches(ref: dict, authors: list[str], projection: dict) -> bool:
    if not projection["projection_lossless"] or not projection["order_preserved"] or not projection["records"]:
        return False
    observed = [record["name"] for record in projection["records"]]
    if _names_equal(authors, observed):
        return True
    is_bibtex = proceedings_venue._BIBTEX_TYPE.match(ref["raw_entry"]) is not None
    if is_bibtex:
        return _source_parenthetical_given_alias_matches(authors, projection, bibtex=True)
    from core.resolve.bibliographic_reconciliation import _authors_status

    if _authors_status(authors, projection["records"]) == ("match", "authors_declared_lists_match"):
        return True
    return _source_parenthetical_given_alias_matches(authors, projection, bibtex=is_bibtex)


def _source_parenthetical_given_alias_matches(
    cited_authors: object, projection: dict, *, bibtex: bool,
) -> bool:
    """Compare a source-declared optional parenthetical given-name token locally."""
    records = projection.get("records")
    if not isinstance(records, list) or not records:
        return False
    normalized_records = []
    changed = False
    token_pattern = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*\Z", re.UNICODE)

    def fully_spelled_words(value: str) -> bool:
        words = value.split(" ")
        return bool(words) and all(
            word and token_pattern.fullmatch(word) is not None
            and sum(character.isalpha() for character in word) > 1
            for word in words
        )

    for record in records:
        if not isinstance(record, dict):
            return False
        name, given, family = record.get("name"), record.get("given"), record.get("family")
        carries_parentheses = any(
            isinstance(value, str) and ("(" in value or ")" in value)
            for value in (name, given, family)
        )
        if not carries_parentheses:
            normalized_records.append(record)
            continue
        if (not all(isinstance(value, str) and value.strip() for value in (name, given, family))
                or any(key in record for key in ("literal", "particle", "suffix"))
                or name != f"{given} {family}"):
            return False
        match = re.fullmatch(r"(?P<base>\S+(?: \S+)*) \((?P<alias>\S+)\)", given)
        if (match is None or not fully_spelled_words(match["base"])
                or not fully_spelled_words(match["alias"])
                or not fully_spelled_words(family)):
            return False
        normalized = dict(record)
        normalized["given"] = match["base"]
        normalized["name"] = f"{match['base']} {family}"
        normalized_records.append(normalized)
        changed = True

    if not changed:
        return False
    normalized_names = [record.get("name") for record in normalized_records]
    if (not isinstance(cited_authors, (list, tuple)) or not cited_authors
            or len(cited_authors) != len(normalized_names)):
        return False
    from core.resolve.bibliographic_reconciliation import _author_name_equivalent

    comparisons = [
        [
            _author_name_equivalent(cited, source)
            for source in normalized_records
        ]
        for cited in cited_authors
    ]
    pairings = [
        [comparison is not False for comparison in row]
        for row in comparisons
    ]
    if (
        any(sum(value is True for value in row) != 1 for row in pairings)
        or any(
            sum(pairings[row][column] is True for row in range(len(pairings))) != 1
            for column in range(len(normalized_names))
        )
        or any(comparisons[index][index] is not True for index in range(len(pairings)))
    ):
        return False
    if bibtex:
        return _names_equal(cited_authors, normalized_names)
    from core.resolve.bibliographic_reconciliation import _authors_status

    return _authors_status(cited_authors, normalized_records) == (
        "match", "authors_declared_lists_match",
    )


def _single_year(value: object) -> str | None:
    if type(value) is int:
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text if re.fullmatch(r"(?:18|19|20)\d{2}", text) else None


def _explicit_citation_year(ref: dict) -> str | None:
    """Read a year only from closed BibTeX or a validated native Parse receipt."""
    raw = ref.get("raw_entry")
    if not isinstance(raw, str):
        return None
    if proceedings_venue._BIBTEX_TYPE.match(raw):
        fields = proceedings_venue._read_closed_bibtex_fields(raw)
        value = proceedings_venue._literal(fields, "year") if fields else None
    else:
        parse = _verified_advisory_parse(ref, raw)
        if not parse or parse.get("status") != "parsed":
            return None
        field = (parse.get("fields") or {}).get("year")
        value = field.get("value") if isinstance(field, dict) else None
    year = _single_year(value)
    return year if year is not None and year == _single_year(ref.get("year")) else None


def _crossref_date_years(value: object) -> set[str] | None:
    if not isinstance(value, dict):
        return None
    parts = value.get("date-parts")
    if not isinstance(parts, list) or not parts:
        return None
    years: set[str] = set()
    for part in parts:
        if (not isinstance(part, list) or not 1 <= len(part) <= 3
                or any(type(item) is not int for item in part)):
            return None
        year = _single_year(part[0])
        if year is None:
            return None
        if len(part) >= 2 and not 1 <= part[1] <= 12:
            return None
        if len(part) == 3:
            if len(part) < 2:
                return None
            try:
                date(part[0], part[1], part[2])
            except ValueError:
                return None
        years.add(year)
    return years


def _discovered_advisory_path(ref: dict, selected: dict, *, recorded: bool = False) -> bool:
    """Use an already identified native discovery, without completing its checks."""
    profile = selected.get("evidence_profile")
    if not isinstance(profile, dict):
        return False
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, dict) else None
    checks = profile.get("checks_completed") if isinstance(profile, dict) else None
    state = selected.get("identity_state")
    if (selected.get("status") != "resolved" or selected.get("retracted")
            or selected.get("via") != "crossref_metadata"
            or selected.get("resolution_basis", (profile or {}).get("resolution_basis")) != "metadata_search"
            or (state != "resolved_strong_discovered" and not (recorded and state is None))
            or not isinstance(adjudication, dict)
            or adjudication.get("identity_status") != "identified"
            or adjudication.get("outcome") != "identified"
            or adjudication.get("check_status") not in ("complete", "incomplete")
            or adjudication.get("refutations") != []
            or not isinstance(checks, list)
            or any(not isinstance(check, str) for check in checks)
            or not {"identifier_authority:doi.org", "identifier_validation:crossref"} <= set(checks)
            or ref.get("doi") not in (None, "")
            or not isinstance(ref.get("raw_entry"), str)
            or re.search(r"\b10\.\d{4,9}/|\bdoi\s*[:=]", ref["raw_entry"], re.I)
            or _explicit_preprint_or_version(ref)):
        return False
    return True


def _certified_crossref_publication(ref: dict, selected: dict, context: object):
    """Bind a selected registered work, citation, title and complete byline."""
    discovered = _discovered_advisory_path(ref, selected)
    if (not isinstance(context, dict)
            or selected.get("status") != "resolved" or selected.get("retracted")
            or (not discovered and (
                selected.get("via") not in {"crossref", "crossref+doi.org"}
                or selected.get("identity_state") != "resolved_strong_declared"
            ))):
        return None
    work = context.get("work")
    if (not isinstance(work, dict) or not isinstance(work.get("publisher"), str)
            or not work["publisher"].strip()
            or work.get("type") not in {"proceedings-article", "journal-article"}):
        return None
    proof = _explicit_bibliography(ref)
    if proof is None:
        return None
    cited, title, authors, doi = proof
    if discovered:
        if doi or not isinstance(context.get("response_sha256"), str) or not re.fullmatch(
            r"[a-f0-9]{64}", context["response_sha256"],
        ):
            return None
        doi = _doi_key(context.get("record_id"))
    if not doi:
        return None
    identity = selected.get("identity") or {}
    adjudication = (selected.get("evidence_profile") or {}).get("bibliographic_adjudication") or {}
    receipt = selected_metadata_receipt_matches(selected)
    if (not isinstance(identity, dict)
            or context.get("record_id") != doi or _doi_key(work.get("DOI")) != doi
            or identity.get("scheme") != "doi" or identity.get("is_strong") is not True
            or _doi_key(identity.get("value")) != doi or adjudication.get("outcome") != "identified"
            or adjudication.get("refutations") or not receipt or receipt["provider"] != "crossref"
            or receipt["record_identity"] != {"scheme": "doi", "value": doi}
            or not _titles_equal(receipt["selected_title"], title)):
        return None
    author_projection = receipt["author_projection"]
    observed_authors = [record["name"] for record in author_projection["records"]]
    from core.resolve.providers.crossref_metadata import _matched_author_projection

    captured_authors = _matched_author_projection(work)
    if (not author_projection["projection_lossless"] or not author_projection["order_preserved"]
            or not captured_authors or any(
                captured_authors[key] != author_projection[key]
                for key in ("source_array_present", "source_item_count", "retained_source_indexes", "records")
            ) or not observed_authors):
        return None
    if not _byline_matches(ref, authors, author_projection):
        return None
    titles = work.get("title")
    if (not isinstance(titles, list) or len(titles) != 1 or not isinstance(titles[0], str)
            or not _titles_equal(titles[0], title)):
        return None
    return work, cited, title, authors, doi, receipt


def _citation_matches_receipt(ref: dict, receipt: dict, observation: dict) -> bool:
    proof = _explicit_bibliography(ref)
    if proof is None or receipt["provider"] != "crossref":
        return False
    cited, title, authors, doi = proof
    doi = doi or _doi_key(receipt["record_identity"].get("value"))
    provenance = observation.get("provenance")
    if not isinstance(provenance, dict):
        return False
    return (
        observation.get("status") == "unverified" and observation.get("reason") == REASON
        and observation.get("cited") == cited
        and provenance == {"provider": "crossref", "record_scheme": "doi", "record_value": doi,
                           "metadata_field": "container-title[0]"}
        and receipt["record_identity"] == {"scheme": "doi", "value": doi}
        and _titles_equal(receipt["selected_title"] or "", title)
        and {row["value"] for row in receipt["venue_variants"]
             if row["metadata_field"] == "matched_venue" and row["source_field"] == "container-title[0]"}
        == {observation.get("observed")}
        and _byline_matches(ref, authors, receipt["author_projection"])
    )


def retained_venue_observation_matches(ref: dict, selected: dict, observation: dict) -> bool:
    """Keep an existing advisory only while its citation and selected receipt agree."""
    receipt = selected_metadata_receipt_matches(selected)
    return (
        receipt is not None
        and (bool(_doi_key(ref.get("doi"))) or _discovered_advisory_path(ref, selected, recorded=True))
        and _current_venue_matches_observation(selected, receipt, observation)
        and _citation_matches_receipt(ref, receipt, observation)
    )


def _current_venue_matches_observation(selected: dict, receipt: dict, observation: dict) -> bool:
    observed = observation.get("observed")
    if not isinstance(observed, str) or not _name(observed):
        return False
    names = {_name(observed), *(_name(row["value"]) for row in receipt["venue_variants"])}
    profile = selected.get("evidence_profile")
    profile = profile if isinstance(profile, dict) else {}
    metadata = profile.get("metadata_match")
    metadata = metadata if isinstance(metadata, dict) else {}
    for value in (
        selected.get("matched_venue"), selected.get("_library_venue"),
        profile.get("matched_venue"), metadata.get("matched_venue"),
    ):
        if value is not None and (not isinstance(value, str) or _name(value) not in names):
            return False
    return True


def recorded_venue_citation_matches(ref: dict, recorded: dict, observation: dict) -> bool:
    """Check a stored display receipt without reconstructing native resolver identity."""
    try:
        receipt = validate_selected_metadata_receipt(recorded.get("selected_metadata_receipt"))
    except (TypeError, ValueError):
        return False
    profile = recorded.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, dict) else None
    direct = (
        recorded.get("via") in {"crossref", "crossref+doi.org"}
        and bool(_doi_key(ref.get("doi"))) and recorded.get("status") == "resolved"
        and not recorded.get("retracted")
        and recorded.get("identity_state") in (None, "resolved_strong_declared")
        and isinstance(adjudication, dict) and adjudication.get("outcome") == "identified"
        and adjudication.get("identity_status") == "identified"
        and adjudication.get("refutations") == []
    )
    return (
        receipt is not None
        and (direct or _discovered_advisory_path(ref, recorded, recorded=True))
        and _recorded_current_identity_matches(recorded, receipt)
        and _current_venue_matches_observation(recorded, receipt, observation)
        and recorded.get("matched_title") == receipt["selected_title"]
        and _citation_matches_receipt(ref, receipt, observation)
    )


def certified_venue_observation(ref: dict, selected: dict, context: object) -> dict | None:
    """Qualify a display-only comparison with the selected direct Crossref DOI deposit."""
    certified = _certified_crossref_publication(ref, selected, context)
    if certified is None:
        return None
    work, cited, title, authors, doi, receipt = certified
    containers = work.get("container-title")
    if not isinstance(containers, list) or len(containers) != 1 or not isinstance(containers[0], str):
        return None
    canonical = " ".join(containers[0].split())
    if not _name(canonical) or {
        value["value"] for value in receipt["venue_variants"]
        if value["metadata_field"] == "matched_venue" and value["source_field"] == "container-title[0]"
    } != {canonical}:
        return None
    aliases, event = work.get("short-container-title", []), work.get("event") or {}
    if not isinstance(aliases, list) or not isinstance(event, dict):
        return None
    variants, short_names = _registered_names(canonical, aliases, event)
    comparison_canonical, comparison_variants = _event_number_comparison_names(canonical, variants, event)
    theme = event.get("theme")
    if (_name(cited) in {_name(value) for value in variants}
            or _shares_series(cited, comparison_variants)
            or _possible_alias(cited, comparison_canonical, comparison_variants, short_names)
            or any(_SCOPE.search(value) for value in (*variants, cited, theme if isinstance(theme, str) else ""))):
        return None
    observation = {
        "cited": cited, "observed": canonical, "status": "unverified", "reason": REASON,
        "provenance": {
            "provider": "crossref", "record_scheme": "doi",
            "record_value": doi, "metadata_field": "container-title[0]",
        },
    }
    return observation if _current_venue_matches_observation(selected, receipt, observation) else None


def _selected_years_match(selected: dict, observed: str) -> bool:
    values = [selected.get("matched_year"), selected.get("publication_date")]
    profile = selected.get("evidence_profile")
    if isinstance(profile, dict):
        values.append(profile.get("matched_year"))
        metadata_match = profile.get("metadata_match")
        if isinstance(metadata_match, dict):
            values.append(metadata_match.get("matched_year"))
    for value in values:
        if value is None:
            continue
        year = _single_year(value)
        if year is None and isinstance(value, str):
            match = re.fullmatch(r"\s*((?:18|19|20)\d{2})(?:-(\d{1,2})(?:-(\d{1,2}))?)?\s*", value)
            if match:
                year = match[1]
                if match[2] is not None and not 1 <= int(match[2]) <= 12:
                    return False
                if match[3] is not None:
                    if match[2] is None:
                        return False
                    try:
                        date(int(year), int(match[2]), int(match[3]))
                    except ValueError:
                        return False
        if year is None or year != observed:
            return False
    return True


def _current_identified_adjudication(selected: dict) -> bool:
    profile = selected.get("evidence_profile")
    adjudication = profile.get("bibliographic_adjudication") if isinstance(profile, dict) else None
    return bool(
        isinstance(adjudication, dict)
        and adjudication.get("outcome") == "identified"
        and adjudication.get("identity_status") == "identified"
        and adjudication.get("check_status") == "complete"
        and adjudication.get("refutations") == []
    )


def _explicit_preprint_or_version(ref: dict) -> bool:
    from core.resolve.sources import _arxiv_citation_identifier_scope

    if any(_arxiv_citation_identifier_scope(ref)):
        return True
    if any(ref.get(key) not in (None, "") for key in (
        "eprint", "archiveprefix", "version", "edition", "arxiv_version", "cited_version",
    )):
        return True
    raw = ref.get("raw_entry")
    if isinstance(raw, str) and proceedings_venue._BIBTEX_TYPE.match(raw):
        fields = proceedings_venue._read_closed_bibtex_fields(raw)
        if fields and any(fields.get(key) for key in (
            "eprint", "archiveprefix", "version", "edition",
        )):
            return True
    proof = _explicit_bibliography(ref)
    return bool(proof and re.search(r"\b(?:arxiv|preprint)\b", proof[0], re.I))


def certified_publication_year_observation(ref: dict, selected: dict, context: object) -> dict | None:
    """Qualify a publication-year comparison for the exact selected Crossref DOI."""
    if (
        not isinstance(context, dict)
        or not isinstance(context.get("response_sha256"), str)
        or not re.fullmatch(r"[a-f0-9]{64}", context["response_sha256"])
        or not isinstance(selected.get("identity"), dict)
        or not (_current_identified_adjudication(selected) or _discovered_advisory_path(ref, selected))
        or _explicit_preprint_or_version(ref)
    ):
        return None
    certified = _certified_crossref_publication(ref, selected, context)
    if certified is None:
        return None
    work, _cited, _title, _authors, doi, _receipt = certified
    cited_year = _explicit_citation_year(ref)
    if cited_year is None:
        return None

    publication_years: set[str] = set()
    source_field = None
    for field in _PUBLICATION_DATE_FIELDS:
        if field not in work:
            continue
        years = _crossref_date_years(work[field])
        if years is None:
            return None
        publication_years.update(years)
        if source_field is None:
            source_field = field
    if len(publication_years) != 1 or source_field is None:
        return None
    observed_year = next(iter(publication_years))
    if cited_year == observed_year:
        return None

    if "issued" in work:
        issued_years = _crossref_date_years(work["issued"])
        if issued_years != {observed_year}:
            return None

    event = work.get("event")
    if event is not None:
        if not isinstance(event, dict):
            return None
        event_years: set[str] = set()
        for field in ("start", "end"):
            if field not in event:
                continue
            years = _crossref_date_years(event[field])
            if years is None:
                return None
            event_years.update(years)
        if cited_year in event_years:
            return None

    if not _selected_years_match(selected, observed_year):
        return None
    observation = {
        "cited": cited_year, "observed": observed_year,
        "status": "unverified", "reason": YEAR_REASON,
        "provenance": {
            "provider": "crossref", "record_scheme": "doi",
            "record_value": doi, "metadata_field": source_field,
        },
    }
    return observation if recorded_publication_year_citation_matches(ref, selected, observation) else None


def _publication_year_citation_matches(ref: dict, receipt: dict, observation: dict) -> bool:
    proof = _explicit_bibliography(ref)
    cited_year = _explicit_citation_year(ref)
    provenance = observation.get("provenance")
    if proof is None or cited_year is None or receipt["provider"] != "crossref":
        return False
    _cited, title, authors, doi = proof
    doi = doi or _doi_key(receipt["record_identity"].get("value"))
    if (observation.get("status") != "unverified" or observation.get("reason") != YEAR_REASON
            or observation.get("cited") != cited_year
            or _single_year(observation.get("observed")) is None
            or observation.get("observed") == cited_year
            or not isinstance(provenance, dict)
            or provenance != {
                "provider": "crossref", "record_scheme": "doi", "record_value": doi,
                "metadata_field": provenance.get("metadata_field"),
            }
            or provenance.get("metadata_field") not in _PUBLICATION_DATE_FIELDS
            or receipt["record_identity"] != {"scheme": "doi", "value": doi}
            or not _titles_equal(receipt["selected_title"] or "", title)
            or not receipt["author_projection"]["projection_lossless"]
            or not receipt["author_projection"]["order_preserved"]
            or not _byline_matches(ref, authors, receipt["author_projection"])):
        return False
    return True


def recorded_publication_year_citation_matches(ref: dict, recorded: dict, observation: dict) -> bool:
    """Keep a finalized year advisory only while its citation and receipt still agree."""
    try:
        receipt = validate_selected_metadata_receipt(recorded.get("selected_metadata_receipt"))
    except (TypeError, ValueError):
        return False
    if not _doi_key(ref.get("doi")) and not _discovered_advisory_path(ref, recorded, recorded=True):
        return False
    if (receipt is None or recorded.get("status") != "resolved"
            or recorded.get("retracted")
            or (recorded.get("via") not in {"crossref", "crossref+doi.org"}
                and not _discovered_advisory_path(ref, recorded, recorded=True))
            or not (_current_identified_adjudication(recorded)
                    or _discovered_advisory_path(ref, recorded, recorded=True))
            or _explicit_preprint_or_version(ref)
            or recorded.get("matched_title") != receipt["selected_title"]
            or not _publication_year_citation_matches(ref, receipt, observation)
            or not _selected_years_match(recorded, observation.get("observed"))):
        return False
    allowed_states = {None, "resolved_strong_declared"}
    if _discovered_advisory_path(ref, recorded, recorded=True):
        allowed_states.add("resolved_strong_discovered")
    if recorded.get("identity_state") not in allowed_states:
        return False
    return _recorded_current_identity_matches(recorded, receipt)


def _recorded_current_identity_matches(recorded: dict, receipt: dict) -> bool:
    """Reject stale current identifiers/bylines when reopening an observation."""
    identity = recorded.get("identity")
    record_doi = receipt["record_identity"]["value"]
    if identity is not None and (
        not isinstance(identity, dict)
        or identity.get("scheme") != "doi" or identity.get("is_strong") is not True
        or _doi_key(identity.get("value")) != record_doi
    ):
        return False
    current_records = recorded.get("matched_author_records")
    records = receipt["author_projection"]["records"]
    if current_records is not None and current_records != records:
        return False
    current_authors = recorded.get("matched_authors")
    if current_authors is not None:
        if not isinstance(current_authors, list) or any(
            not isinstance(name, str) or not name.strip() for name in current_authors
        ):
            return False
        if current_authors not in (
            [item["name"] for item in records], [item.get("family") for item in records],
        ):
            return False
    resolved_identifier = recorded.get("resolved_identifier")
    if resolved_identifier is not None and (
        not isinstance(resolved_identifier, dict)
        or resolved_identifier.get("type") != "doi"
        or _doi_key(resolved_identifier.get("value")) != record_doi
    ):
        return False
    identifiers = recorded.get("identifiers")
    if identifiers is not None:
        if not isinstance(identifiers, dict):
            return False
        for key in ("doi", "identity"):
            value = identifiers.get(key)
            if value in (None, ""):
                continue
            if isinstance(value, dict):
                if value.get("scheme", value.get("type", "doi")) != "doi":
                    return False
                value = value.get("value")
            if _doi_key(value) != record_doi:
                return False
    return True


def attach_registered_publication_year_observation(ref: dict, selected: dict, context: object) -> None:
    observation = certified_publication_year_observation(ref, selected, context)
    if observation is None:
        return
    from core.resolve.bibliographic_reconciliation import _replace_integrity_field, reconcile_bibliographic_metadata

    report = reconcile_bibliographic_metadata(ref, selected)
    year = report["fields"].get("year")
    if isinstance(year, dict) and year.get("status") in {"mismatch", "identity_conflict", "version_difference"}:
        return
    report = _replace_integrity_field(report, "year", observation)
    selected["bibliographic_integrity"] = report


def attach_registered_venue_observation(ref: dict, selected: dict, context: object) -> None:
    observation = certified_venue_observation(ref, selected, context)
    if observation is not None:
        from core.resolve.bibliographic_reconciliation import _replace_integrity_field, reconcile_bibliographic_metadata

        report = reconcile_bibliographic_metadata(ref, selected)
        venue = report["fields"].get("venue")
        if venue is not None and {**venue, "reason": REASON} == observation:
            report["fields"]["venue"] = observation
            selected["bibliographic_integrity"] = report
        elif _discovered_advisory_path(ref, selected) and (
            venue is None or venue.get("status") in {"not_assessed", "unverified"}
        ):
            selected["bibliographic_integrity"] = _replace_integrity_field(report, "venue", observation)
    attach_registered_publication_year_observation(ref, selected, context)
