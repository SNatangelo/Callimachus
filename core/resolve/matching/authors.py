# core/resolve/matching/authors.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author representation and comparison."""

import re
import unicodedata

try:
    from core.parse.authoryear import _CITATION_SIGNAL_RE
    from core.parse.bibtex_fields import _read_closed_bibtex_fields
except ImportError:  # direct execution
    from parse.authoryear import _CITATION_SIGNAL_RE
    from parse.bibtex_fields import _read_closed_bibtex_fields
from ..word_lists import word_list

# A near-exact title is the same work — an author "mismatch" there is usually a
# garbage-parsed author, an initial, a group author or a diacritic, not a real
# conflict. Below this overlap a first-author contradiction is a strong signal of
# a *different* work with a similar title (a title collision).

AUTHOR_CONFLICT_MAX_OVERLAP = 0.90

_AUTHOR_CONFLICT_STOPWORDS = frozenset(word_list("author_words", "not_authors"))

def _fold_author(name: str | None) -> str:
    """Diacritic-fold + lowercase a first-author token for comparison."""
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z ]", "", text).strip()

_GERMAN_UMLAUT_DIGRAPHS = str.maketrans({
    "ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
})


def _expand_german_umlauts(text: str) -> str:
    """Write ä/ö/ü as ae/oe/ue (müller -> mueller); other characters are untouched."""
    return unicodedata.normalize("NFC", text).translate(_GERMAN_UMLAUT_DIGRAPHS)


def _german_umlaut_transliteration(first: object, second: object) -> bool:
    """Whether one name is the other with its ä/ö/ü written ae/oe/ue.

    Needs the unfolded text: Mueller and Müller are the same name, but Mueller
    and Muller (no umlaut anywhere) are not. Folding would erase that evidence.
    """
    first_text = unicodedata.normalize("NFC", str(first or ""))
    second_text = unicodedata.normalize("NFC", str(second or ""))
    for text, other in ((first_text, second_text), (second_text, first_text)):
        expanded = _expand_german_umlauts(text)
        if expanded != text and _fold_author(expanded) == _fold_author(other):
            return True
    return False

def _is_author_acronym(short: str, long: str) -> bool:
    """Whether ``short`` reads as an acronym of ``long`` (initials, dropping the
    small connective words) — e.g. "unctad" of "un trade and development"."""
    short = re.sub(r"[^a-z]", "", short)
    if not (2 <= len(short) <= 10):
        return False
    initials = "".join(word[0] for word in re.findall(r"[a-z]+", long))
    remaining = iter(initials)
    return all(ch in remaining for ch in short)

_TRAILING_INITIALS = re.compile(r"(?:[A-Z]\.?-?){1,3}")
_NAME_SUFFIXES = frozenset(word_list("author_words", "name_suffixes"))
# Initials printed before a family: dotted ("Y.", "J.-P.") or one bare letter.
_LEADING_INITIAL = re.compile(r"(?:[A-Z]\.-?)+|[A-Z]")


def _name_family(name: object) -> str:
    """Folded family name of one printed author name.

    "Reck, M." and the Vancouver "Reck M" both give "reck", "DU Y" gives
    "du", "Yann LeCun" gives "lecun", "Y. LI" gives "li" and "King ML III"
    gives "king": initials and generational suffixes are never the family.
    """
    if not isinstance(name, str) or not name.strip():
        return ""
    text = name.strip()
    if "," in text:
        return _fold_author(text.split(",", 1)[0])
    words = text.split()
    while len(words) > 1 and _fold_author(words[-1]) in _NAME_SUFFIXES:
        words.pop()
    if (
        len(words) > 1 and _TRAILING_INITIALS.fullmatch(words[-1])
        # "Y. LI": the leading part is the initials, the last word the family.
        and not all(_LEADING_INITIAL.fullmatch(word) for word in words[:-1])
    ):
        return _fold_author(" ".join(words[:-1]))
    return _fold_author(words[-1])


def _name_may_be_registered(name: object, families) -> bool:
    """Whether a printed author name can be one of the registered families.

    The family read by ``_name_family`` is compared as usual. Without a comma
    the printing order is unknown ("Zhang Wei", "Wei LI"), so any other word
    of the name equal to a registered family word also matches: such a name
    contradicts the record only when it shares no word with it.
    """
    families = [family for family in families if isinstance(family, str) and family]
    family = _name_family(name)
    if len(family) >= 2 and any(_author_names_may_match(family, row) for row in families):
        return True
    if not isinstance(name, str) or "," in name:
        return False
    words = set(re.findall(r"[a-z]{2,}", _fold_author(name if isinstance(name, str) else "")))
    registered = {word for row in families for word in re.findall(r"[a-z]{2,}", row)}
    return bool((words - _NAME_SUFFIXES) & registered)


# Family-name particles that a parser can leave alone as the "family".
_FAMILY_PARTICLES = frozenset(word_list("author_words", "surname_particles"))

# Name prefixes written joined to the family ("Al-Sayed", "Ou-Yang",
# "St-Pierre", "McDonald", "O'Brien", "D'Angelo").  Folding drops the joint,
# so "alsayed" may be Al-Sayed or an unrelated name ("dong" is not D'Ong):
# with one of them as the only difference the pair is undecided, never
# evidence of the same author, but never a conflict either.
_JOINED_NAME_PREFIXES = _FAMILY_PARTICLES | frozenset(word_list("author_words", "joined_surname_prefixes"))


def _title_hit_shares_parsed_author(ref: dict, hit: dict) -> bool | None:
    """Whether a title-only hit has one of the parsed cited authors.

    Only authors the parser read from the author field count, never a word
    guessed from the entry head. None when either side has no readable family
    name: nothing was compared.
    """
    names = [name for name in ref.get("authors") or () if isinstance(name, str)]
    if not names and isinstance(ref.get("first_author"), str):
        names = [ref["first_author"]]
    names = [name for name in names if _name_family(name)]
    records = [row for row in hit.get("matched_author_records") or () if isinstance(row, dict)]
    matched = [
        family for family in (
            [_name_family(row.get("family")) for row in records if row.get("family")]
            or [_name_family(name) for name in hit.get("matched_authors") or ()]
        ) if family
    ]
    if not names or not matched:
        return None
    return any(_name_may_be_registered(name, matched) for name in names)


def _title_hit_contradicts_parsed_authors(ref: dict, hit: dict) -> bool:
    """Whether a title-only hit's authors exclude every parsed cited author.

    An unread list on either side refutes nothing: a real title under invented
    authors is not the cited work.
    """
    return _title_hit_shares_parsed_author(ref, hit) is False


def _contained_family(short: str, long: str) -> bool:
    """Whether folded family ``short`` is written inside folded name ``long``.

    Folding drops hyphens and joins double-barrelled names ("Roy-Byrne" is
    "roybyrne"), so a family of three or more letters is contained when it is
    a whole word of ``long`` or begins or ends one word of it with at least
    three more letters ("roy" and "byrne" of "roybyrne", "garcia" of
    "garcialopez"); never with fewer ("chen" of "cheng", "wang" of "hwang",
    "ross" of "rossi", "ong" of "dong").  A shorter family must be a whole word
    ("li" of "li wei", never of "williams"), except a lone particle, which may
    only begin ``long`` ("de" of "dewit"), and a single letter, an initial,
    which must begin a word of ``long`` ("z" of "zuloaga").
    """
    if not short or short not in long:
        return False
    words = long.split()
    if short in words:
        return True
    if len(short) >= 3 and any(
        len(word) - len(short) >= 3 and (word.startswith(short) or word.endswith(short))
        for word in words
    ):
        return True
    if len(short) == 1:
        return any(word.startswith(short) for word in words)
    return short in _FAMILY_PARTICLES and long.startswith(short)


def _author_names_equivalent(first: str, second: str) -> bool:
    """Whether two folded names are evidence of the same author."""
    return bool(
        first == second
        or _contained_family(first, second)
        or _contained_family(second, first)
        or _is_author_acronym(first, second)
        or _is_author_acronym(second, first)
    )


def _joined_prefix_variant(first: str, second: str) -> bool:
    """Whether one folded family is the other behind a joined name prefix."""
    short, long = sorted((first, second), key=len)
    return len(short) >= 3 and any(
        word.endswith(short) and word[:-len(short)] in _JOINED_NAME_PREFIXES
        for word in long.split()
    )


def _author_names_may_match(first: str, second: str) -> bool:
    """Whether two folded names can be one author, so they never conflict.

    Wider than ``_author_names_equivalent``: a pair undecided only by a
    folded-away joint ("alsayed"/"sayed", "dong"/"ong") is no contradiction.
    Use it where a match suppresses a conflict, never as positive support.
    """
    return (
        _author_names_equivalent(first, second)
        or _joined_prefix_variant(first, second)
        # A prefix written apart or joined ("Al Sayed", "Al-Sayed", "Van der Berg").
        or first.replace(" ", "") == second.replace(" ", "")
    )

def _is_lone_initial(name: object) -> bool:
    """Whether a registered family name is only an initial ("D."): it names nobody."""
    return sum(char.isalpha() for char in str(name or "")) == 1


def _genuine_author_conflict(
    profile: dict | None, *, title_equivalent: bool | None = None,
) -> bool:
    """Whether a metadata match's first authors genuinely contradict.

    Callers that supply ``title_equivalent`` suppress a conflict at high
    directional overlap only when full-title equivalence is established.
    Callers without title-equivalence evidence retain the legacy overlap rule.
    Diacritics, containment and acronym/expansion are folded away, and obvious
    non-author tokens (legal-citation words like "see"/"id") are ignored, so
    the result flags a real different-work collision rather than parsing noise.
    """
    if not isinstance(profile, dict) or profile.get("author_match") is True:
        return False
    overlap = profile.get("title_overlap")
    if overlap is None or (
        overlap >= AUTHOR_CONFLICT_MAX_OVERLAP and title_equivalent is not False
    ):
        return False
    cited = _fold_author(profile.get("cited_first_author"))
    matched = _fold_author(profile.get("matched_first_author"))
    if not cited or not matched or cited in _AUTHOR_CONFLICT_STOPWORDS:
        return False
    if _is_lone_initial(profile.get("matched_first_author")):
        return False
    if _author_names_may_match(cited, matched):
        return False
    if _german_umlaut_transliteration(
        profile.get("cited_first_author"), profile.get("matched_first_author"),
    ):
        return False  # Müller cited, Mueller recorded: the same name
    return True

def _anchored_metadata_author_conflict(
    profile: dict | None,
    ay_surname: str | None,
    source_author: str | None = None,
) -> bool:
    """Detect a reliable parsed-author contradiction for metadata DOI promotion.

    Unlike the global title-collision guard, this is used only after the parser
    supplied an author-year surname anchor.  It deliberately does not apply the
    near-exact-title exception: a discovered DOI is not authoritative when the
    citation's independently parsed author contradicts that record.
    """
    if not isinstance(profile, dict) or profile.get("author_match") is not False:
        return False
    anchor = _fold_author(ay_surname)
    cited = _fold_author(profile.get("cited_first_author"))
    matched = _fold_author(profile.get("matched_first_author"))
    if not anchor or not cited or not matched or cited in _AUTHOR_CONFLICT_STOPWORDS:
        return False
    if _is_lone_initial(profile.get("matched_first_author")):
        return False
    # A multi-word author field may be a group-author expansion rather than a
    # personal surname (for example UNCTAD).  It is not a reliable collision
    # anchor without a stronger structured author representation.
    if " " in cited or " " in matched:
        return False
    if not _author_names_equivalent(anchor, cited):
        return False
    full_source = _fold_author(source_author)
    if full_source and _author_names_may_match(full_source, matched):
        return False
    return not (
        _author_names_may_match(cited, matched)
        # ``cited``/``matched`` are folded: read the umlaut from the profile text.
        or _german_umlaut_transliteration(
            profile.get("cited_first_author"), profile.get("matched_first_author"),
        )
    )

_AUTHOR_BLOCK_SPLIT = r"\s+(?:and|&)\s+|,|;"

# How many words an author block may run to before the text is prose rather than a
# name list.  Six covers "American Psychiatric Association." and "Fed. Foreign Off.";
# a footnote sentence runs well past it.

_AUTHOR_BLOCK_MAX_WORDS = 6

def _author_key_from(segment: str, clean: str) -> str | None:
    """The surname carried by an already-isolated author block."""
    initialized = re.fullmatch(
        r"\s*(?:[A-Z]\.\s*){1,3}"
        r"(?P<surname>[A-Z][^\W\d_][\w'’.-]*?)\.?\s*",
        segment,
    )
    if initialized:
        return initialized.group("surname").lower()
    tokens = re.findall(r"[A-Z][^\W\d_][\w'’.-]*", segment)
    if len(tokens) >= 2:
        if re.fullmatch(r"[A-Z]{1,4}", tokens[1]):
            return tokens[0].lower()
        return tokens[-1].lower()
    m = re.match(r"\s*([A-Z][^\W\d_][\w'’.-]+)", clean)
    return m.group(1).lower() if m else None

def _first_author_key(raw_entry: str | None) -> str | None:
    if not raw_entry:
        return None
    from core.parse.reference_readers import parse_entry

    parsed = parse_entry(raw_entry, include_generic=False)
    author = parsed["fields"].get("first_author")
    if author is not None:
        return author["value"].casefold()
    if parsed["status"] == "ambiguous":
        return None
    return _generic_first_author_key(raw_entry)


def _closed_bibtex_first_author_anchor(
    raw_entry: str | None,
) -> tuple[str, str] | None:
    """Return a surname key and full name from one literal BibTeX author field."""
    fields = _read_closed_bibtex_fields(raw_entry)
    if fields is None:
        return None
    author = fields.get("author")
    if (
        author is None
        or len(author.parts) != 1
        or author.kinds[0] not in {"braced", "quoted"}
    ):
        return None

    value = author.parts[0]
    depth = 0
    quoted = False
    escaped = False
    author_parts = []
    part_start = 0
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if quoted:
            if char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
            continue
        if char == "{":
            depth += 1
            continue
        if char == "}":
            if depth == 0:
                return None
            depth -= 1
            continue
        if (
            depth == 0
            and value[index:index + 3].casefold() == "and"
            and (index == 0 or value[index - 1].isspace())
            and (index + 3 == len(value) or value[index + 3].isspace())
        ):
            if index == 0 or index + 3 == len(value):
                return None
            author_part = value[part_start:index].strip()
            if not author_part or author_part.casefold() == "and":
                return None
            author_parts.append(author_part)
            part_start = index + 3
    if depth or quoted or escaped:
        return None
    last_author = value[part_start:].strip()
    if not last_author:
        return None
    first_author = author_parts[0] if author_parts else last_author
    if (
        not first_author
        or any(char in first_author for char in "{}\\\"")
    ):
        return None

    key = _first_author_key(first_author)
    return (key, first_author) if key else None

def _generic_first_author_key(raw_entry: str | None) -> str | None:
    """Author matching for entries without a supported structural field read."""
    if not raw_entry:
        return None
    # Strip LaTeX artifacts that interfere with name extraction:
    #   {\L}ukasz  -> ukasz  (braces + \L command removed)
    #   \L{}ukasz  -> ukasz  (\L{} command removed)
    #   {Vinyals   -> Vinyals (braces stripped)
    clean = re.sub(r"[{}]", "", raw_entry)
    clean = re.sub(r"\\[a-zA-Z]+\s*\{\}", "", clean)
    clean = re.sub(r"\\[a-zA-Z]+", "", clean)
    # A leading citation signal ("See, e.g., ", "Cf. ") is not part of the author
    # block: without stripping it, "See, e.g., Anne Edmundson..." keys on "see"
    # rather than the real first author. Only a LEADING signal is stripped — one
    # buried mid-sentence ("... has also visualized ... See Barrett Lyon...") is
    # not the entry's own opening and must not be touched.
    clean = _CITATION_SIGNAL_RE.sub("", clean, count=1)
    try:
        from core.parse.parsing_common import (
            _closed_colon_author_entry,
            _collective_personal_author_head,
        )
    except ImportError:  # direct execution fallback
        from parse.parsing_common import (
            _closed_colon_author_entry,
            _collective_personal_author_head,
        )
    collective_head = _collective_personal_author_head(clean)
    if collective_head is not None:
        return collective_head[1].lower()
    # A small set of complete quoted-article references starts with a given
    # initial and surname closed by a period. Read that author only when the
    # next source text is one balanced literal title; never scan the title for
    # a surname-looking word.
    closed_initial_given = re.match(
        r"\s*(?:[A-Z]\.\s*){1,3}"
        r"(?P<surname>[A-Z][^\W\d_][\w'’.-]*)\.\s*"
        r"(?:“[^“”\r\n]+”|\"[^\"\r\n]+\")",
        clean,
    )
    if closed_initial_given:
        return closed_initial_given.group("surname").lower()
    # Some biomedical and edited-reference styles put the surname before
    # undotted initials (``Smith J Jones RD.`` / ``Smith JR.``).  Accept that
    # order only when the initials are followed by evidence that the author
    # block has closed: a list separator, an ``et al.`` marker, another
    # surname-plus-initials pair, or a period-terminated final initial before
    # the title. This avoids
    # treating a surname mentioned later in prose as the cited author.
    surname_initial = re.match(
        r"\s*(?P<surname>[A-Z][^\W\d_][\w'’.-]*)(?:\s*,\s*|\s+)"
        r"(?P<initials>(?:(?:[A-Z](?:-[A-Z])?|[A-Z]{2,4})\b\.?"
        r"(?:\s+(?:[A-Z](?:-[A-Z])?|[A-Z]{2,4})\b\.?)*))"
        r"(?P<tail>.*)",
        clean,
        re.DOTALL,
    )
    if surname_initial:
        initials = surname_initial.group("initials")
        tail = surname_initial.group("tail")
        has_list_separator = re.match(r"\s*(?:,|;|&|\band\b)", tail) is not None
        has_et_al = re.match(
            r"\s+et\s+al\.?(?=\s|[,;.]|$)", tail, re.IGNORECASE,
        ) is not None
        has_next_author = re.match(
            r"\s+[A-Z][^\W\d_][\w'’.-]*\s+"
            r"(?:[A-Z](?:-[A-Z])?|[A-Z]{2,4})\b",
            tail,
        ) is not None
        has_parenthesized_year = re.match(
            r"\s*\(\s*(?:18|19|20)\d{2}[a-z]?\s*\)\s+\S",
            tail,
            re.IGNORECASE,
        ) is not None
        has_period_terminated_initial = (
            initials.rstrip().endswith(".")
            and re.match(r"\s+[A-Z]", tail) is not None
            # A following surname closed by an author-list separator belongs
            # to the existing natural-order name grammar (Alex P. Rivera, ...).
            # Its middle initial does not close a surname-first author head.
            and re.match(
                r"\s+[A-Z][^\W\d_][\w'’.-]*(?=\s*(?:[,;]|&|\band\b))",
                tail,
            ) is None
        )
        has_closed_colon_tail = (
            re.match(r"\s*:", tail) is not None
            and _closed_colon_author_entry(raw_entry)
        )
        if (
            has_list_separator
            or has_et_al
            or has_next_author
            or has_parenthesized_year
            or has_period_terminated_initial
            or has_closed_colon_tail
        ):
            return surname_initial.group("surname").lower()
    initialed = re.match(
        r"\s*(?:[A-Z]\.\s*){1,3}"
        r"(?P<surname>[A-Z][^\W\d_][\w'’.-]+)"
        r"(?=\s*(?:,|\band\b|&))",
        clean,
    )
    if initialed:
        return initialed.group("surname").lower()
    m = re.match(r"\s*([A-Z][^\W\d_][\w'’.-]+)\s+[A-Z]{2,4}\b", clean)
    if m:
        return m.group(1).lower()
    m = re.match(r"\s*([A-Z][^\W\d_][\w'’.-]+),\s*[A-Z]", clean)
    if m:
        return m.group(1).lower()
    m = re.match(r"\s*[A-Z][^\W\d_][\w'’.-]+(?:\s+[A-Z]\.)+\s+([A-Z][^\W\d_][\w'’.-]+)", clean)
    if m:
        return m.group(1).lower()
    plain = re.split(_AUTHOR_BLOCK_SPLIT, clean, maxsplit=1)[0].strip()
    # In "Bivins R. 2000. Sex cells: gender ..." or "Alex Krizhevsky. Learning multiple
    # layers ..." the author block closes with a period, not a comma, so a comma-only
    # split swallows the title and the last capitalised word is read as the author --
    # "sex", "technical", "encyclopedia". Cut at a period as well, with three limits:
    # not one closing an initial ("Bivins R."), not when the cut leaves only a legal
    # signal word ("Cf. Carol Rose, ..." must still give Rose), and not when what
    # precedes the period runs longer than a name block, which is how a prose footnote
    # reads ("Barrett Lyon has also visualized the impact of Iran's ...").
    cut = re.split(_AUTHOR_BLOCK_SPLIT + r"|(?<![A-Z])\.\s+", clean, maxsplit=1)[0].strip()
    if len(cut.split()) <= _AUTHOR_BLOCK_MAX_WORDS:
        key = _author_key_from(cut, clean)
        if key and _fold_author(key) not in _AUTHOR_CONFLICT_STOPWORDS:
            return key
    return _author_key_from(plain, clean)

def _explicit_preyear_surnames(ref: dict) -> list[str]:
    """Return named surnames from the bibliography author block, conservatively."""
    raw = str(ref.get("raw_entry") or "")
    year = str(ref.get("year") or "")
    if not raw or not re.fullmatch(r"(?:18|19|20)\d{2}", year):
        return []
    before_year = re.split(rf"\b{re.escape(year)}\b", raw, maxsplit=1)[0]
    author_block = re.split(r"\bet\s+al\.?", before_year, maxsplit=1, flags=re.I)[0]
    names = [
        match.group(1)
        for match in re.finditer(
            r"(?:^|[,;]\s*|\band\s+|&\s*)"
            r"([A-Z][A-Za-z'’.-]{1,})\s*,?\s+"
            r"(?:[A-Z](?:[.-]?\s*)){1,8}"
            r"(?=,|;|\bet\s+al\b|\band\b|&|\s*\(?\s*$)",
            author_block,
        )
    ]
    return list(dict.fromkeys(_fold_author(name) for name in names if _fold_author(name)))

def requires_same_work_correction_author_gate(ref: dict) -> bool:
    """Whether an entry declares enough named authors for the exceptional route."""
    return len(_explicit_preyear_surnames(ref)) >= 2
