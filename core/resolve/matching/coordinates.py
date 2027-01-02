# core/resolve/matching/coordinates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bibliographic coordinate representation and comparison."""

import html
import html.entities
import re
import unicodedata
from .journal_place import without_journal_place
from .occupant_identity import listed_as_one_journal

try:
    from core.parse.ranges import double_number_against_its_part, roman_in_arabic_digits
    from core.parse.citation_coordinates import (
        _prefixed_locator_token_parts,
        _surname_first_author_list_end,
        _uniform_prefixed_locator_range_parts,
    )
except ImportError:  # direct execution
    from parse.ranges import double_number_against_its_part, roman_in_arabic_digits
    from parse.citation_coordinates import (
        _prefixed_locator_token_parts,
        _surname_first_author_list_end,
        _uniform_prefixed_locator_range_parts,
    )
from ..word_lists import word_list

_CITED_COORDINATE_FIELDS = {
    "container": "container-title",
    "volume": "volume",
    "issue": "issue",
    "article_page_range": "page",
    "chapter_page_range": "page",
    "elocator": "page",
    "article_number": "article-number",
    "article_locator": "page",
}

_CONTAINER_INITIAL_IGNORES = frozenset(word_list("venue_words", "small_words_in_journal_initials"))

_CONTAINER_PREFIX_FUNCTION_WORDS = frozenset(word_list("venue_words", "small_words_in_journal_names"))

_CONTAINER_SERIES_MARKERS = frozenset(word_list("venue_words", "series_words"))

def _coordinate_value(ref: dict, kind: str) -> str | None:
    """Return one non-empty normalized cited-coordinate value."""
    for item in ref.get("cited_coordinates") or ():
        if isinstance(item, dict) and item.get("kind") == kind:
            value = item.get("normalized_value")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None

def _expand_abbreviated_page_range(value: str) -> str:
    match = re.fullmatch(r"(\d+)-(\d+)", value)
    if match is None or len(match[2]) >= len(match[1]):
        return value
    start = int(match[1])
    base = 10 ** len(match[2])
    end = (start // base) * base + int(match[2])
    if end < start:
        end += base
    return f"{start}-{end}"

def _first_page_of_impossible_range(value: str) -> str:
    """Keep the first page of a registered range no article spans ("1477-14797")."""
    match = re.fullmatch(r"(\d{1,9})-(\d{1,9})", value)
    return match[1] if match and int(match[2]) - int(match[1]) > 5000 else value

def _same_printed_range_with_electronic_extension(cited: str, matched: str) -> bool:
    """Match a complete printed interval when metadata appends a positive e-page."""
    cited_match = re.fullmatch(r"(\d+)-(\d+)", cited)
    matched_match = re.fullmatch(r"(\d+-\d+)\.e([1-9]\d*)", matched)
    if cited_match is None or matched_match is None:
        return False
    cited_range = _expand_abbreviated_page_range(cited)
    matched_range = _expand_abbreviated_page_range(matched_match[1])
    cited_start, cited_end = map(int, cited_range.split("-", maxsplit=1))
    matched_start, matched_end = map(int, matched_range.split("-", maxsplit=1))
    return (
        cited_start <= cited_end
        and matched_start <= matched_end
        and cited_range == matched_range
    )

def _coordinate_comparison_value(kind: str, value: object) -> str:
    """Return the conservative comparison form for a cited coordinate."""
    text = html.unescape(str(value)).strip()
    text = re.sub(r"[‐‑‒–—−]", "-", text)
    if kind == "elocator":
        prefixed_range = re.fullmatch(
            r"([A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*)\s*-\s*"
            r"([A-Za-z][A-Za-z0-9]*\d[A-Za-z0-9]*)",
            text,
            re.I,
        )
        if prefixed_range is not None:
            start, end = prefixed_range.groups()
            if start.casefold() == end.casefold():
                # Providers may print one electronic locator as a repeated range.
                text = start
            else:
                # Normalize separator spacing only for prefixed locator tokens.
                text = f"{start}-{end}"
    if kind in {"issue", "article_page_range", "chapter_page_range"}:
        text = re.sub(r"\s*-\s*", "-", text)
    if kind == "issue":
        # Providers print "03" for issue 3 and vary the case of "Suppl".
        text = re.sub(r"(?<!\d)0+(?=\d)", "", text).casefold()
        supplement = _SUPPLEMENT_ISSUE.fullmatch(text)
        if supplement is not None:
            # "Suppl 1", "Suppl_1", "Supplement 1", "Suppl. 1" and "S1" are one issue.
            text = f"suppl {supplement[1]}" if supplement[1] else "suppl"
    if kind in {"article_page_range", "chapter_page_range"}:
        text = _expand_abbreviated_page_range(text)
    if kind == "container":
        text = without_journal_place(text).casefold().replace("&", " and ")
        text = re.sub(r"[^\w]+", " ", text)
        text = re.sub(r"^the\s+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if kind in {"volume", "issue"}:
        text = roman_in_arabic_digits(text)
    return text.casefold() if kind in {"container", "elocator", "article_number", "article_locator"} else text

_SUPPLEMENT_ISSUE = re.compile(r"(?:s|suppl(?:ement)?\.?)[\s_-]*(\d+)|suppl(?:ement)?\.?")


def _supplement_against_bare_number(first: str, second: str) -> bool:
    """Whether one compared issue is a supplement and the other a bare number.

    Providers print a supplement as its own number ("1" for "Suppl 1") or as
    the number of the issue it accompanies, so the bare number is no evidence.
    """
    return any(
        _SUPPLEMENT_ISSUE.fullmatch(supplement) is not None and number.isdigit()
        for supplement, number in ((first, second), (second, first))
    )


def _single_letters_joined(text: str) -> str:
    """Join runs of single-letter words ("u s a" -> "usa") of a container value."""
    return re.sub(
        r"\b[a-z](?: [a-z]\b)+",
        lambda match: match.group(0).replace(" ", ""),
        text,
    )

def _neutral_prefixed_range_comparison(
    cited_value: str, msg: dict,
) -> tuple[str, str | None]:
    """Compare a role-ambiguous prefixed range only with complete native ranges."""
    cited_parts = _uniform_prefixed_locator_range_parts(cited_value)
    if cited_parts is None:
        return "inconclusive", None
    cited_normalized = f"{cited_parts[0]}{cited_parts[1]}-{cited_parts[0]}{cited_parts[2]}"
    compatible: list[tuple[str, str]] = []
    first_page_value: str | None = None
    for field in ("page", "article-number"):
        candidate = msg.get(field)
        if candidate is None or not str(candidate).strip():
            continue
        value = str(candidate)
        candidate_parts = _uniform_prefixed_locator_range_parts(value)
        if candidate_parts is not None:
            normalized = (
                f"{candidate_parts[0]}{candidate_parts[1]}-"
                f"{candidate_parts[0]}{candidate_parts[2]}"
            )
            compatible.append((normalized, value))
            continue
        if field == "page":
            scalar_parts = _prefixed_locator_token_parts(value)
            if scalar_parts == cited_parts[:2]:
                first_page_value = value

    if not compatible:
        return "inconclusive", first_page_value
    candidate_values = {normalized for normalized, _value in compatible}
    if len(candidate_values) > 1:
        return "inconclusive", None
    matched_value = compatible[0][1]
    normalized_value = next(iter(candidate_values))
    if first_page_value is not None and normalized_value != cited_normalized:
        return "inconclusive", None
    return (
        "match" if normalized_value == cited_normalized else "mismatch",
        matched_value,
    )

def _container_comparison_is_ambiguous(cited_value: str, matched_value: str) -> bool:
    """Recognize venue forms that cannot safely support a mismatch."""
    cited = _coordinate_comparison_value("container", cited_value)
    matched = _coordinate_comparison_value("container", matched_value)
    cited_tokens = cited.split()
    matched_tokens = matched.split()
    if not cited_tokens or not matched_tokens:
        return True
    cited_initials = "".join(
        token[0] for token in cited_tokens if token not in _CONTAINER_INITIAL_IGNORES
    )
    matched_initials = "".join(
        token[0] for token in matched_tokens if token not in _CONTAINER_INITIAL_IGNORES
    )
    # A one-token acronym has only one token initial (``BMJ`` -> ``b``), so the
    # ordinary initials comparison cannot see that it expands to "British
    # Medical Journal". Treat this as ambiguity, never as a mismatch.
    for short_tokens, short_value, long_initials in (
        (cited_tokens, cited_value, matched_initials),
        (matched_tokens, matched_value, cited_initials),
    ):
        compact = re.sub(r"[^A-Za-z]", "", short_value).casefold()
        if (
            len(short_tokens) == 1
            and 2 <= len(compact) <= 10
            and compact == long_initials
        ):
            return True
    if len(cited_initials) >= 2 and cited_initials == matched_initials:
        return True
    all_tokens = set(cited_tokens) | set(matched_tokens)
    if all_tokens & _CONTAINER_SERIES_MARKERS:
        return True
    shared = (
        set(cited_tokens) & set(matched_tokens)
    ) - _CONTAINER_INITIAL_IGNORES - {"journal", "journals"}
    has_abbreviation = any(
        len(token) <= 4 for token in (*cited_tokens, *matched_tokens)
    )
    return bool(
        (shared and has_abbreviation)
        or _container_ordered_prefix_abbreviation(cited_tokens, matched_tokens)
    )

def _container_ordered_prefix_abbreviation(
    cited_tokens: list[str], matched_tokens: list[str],
) -> bool:
    """Recognize aligned word-prefix venue abbreviations as inconclusive.

    This does not equate venues. It only avoids treating a compact, ordered
    abbreviation as decisive contrary evidence when every semantic token can
    be aligned to the other form. Function words may be omitted. A trailing
    acronym is accepted only when its letters are derivable from the aligned
    preceding title words.
    """
    cited = [
        token for token in cited_tokens
        if token not in _CONTAINER_PREFIX_FUNCTION_WORDS
    ]
    matched = [
        token for token in matched_tokens
        if token not in _CONTAINER_PREFIX_FUNCTION_WORDS
    ]
    if not cited or not matched:
        return False

    def is_prefix_abbreviation(left: str, right: str) -> bool:
        if left == right:
            return False
        shorter, longer = (left, right) if len(left) < len(right) else (right, left)
        return (
            len(shorter) >= 3
            and shorter.isalpha()
            and longer.isalpha()
            and longer.startswith(shorter)
        )

    aligned_canonical_words: list[str] = []
    prefix_used = False
    index = 0
    while index < min(len(cited), len(matched)):
        cited_token = cited[index]
        matched_token = matched[index]
        if cited_token == matched_token:
            aligned_canonical_words.append(cited_token)
        elif is_prefix_abbreviation(cited_token, matched_token):
            aligned_canonical_words.append(matched_token)
            prefix_used = True
        elif is_prefix_abbreviation(matched_token, cited_token):
            aligned_canonical_words.append(cited_token)
            prefix_used = True
        else:
            return False
        index += 1

    if index == len(cited) == len(matched):
        return prefix_used
    if not prefix_used:
        return False

    # An acronym may trail either the cited abbreviation or the expanded
    # provider title, but it must be derivable from all aligned title words.
    acronym = "".join(word[0] for word in aligned_canonical_words)
    if len(acronym) < 2:
        return False
    if index == len(cited) and len(matched) == index + 1:
        return matched[index] == acronym
    if index == len(matched) and len(cited) == index + 1:
        return cited[index] == acronym
    return False

def _same_pure_article_number(cited_value: str, matched_value: str) -> bool:
    cited = cited_value.strip()
    matched = matched_value.strip()
    return (
        re.fullmatch(r"[0-9]+", cited) is not None
        and re.fullmatch(r"[0-9]+", matched) is not None
        and (cited.lstrip("0") or "0") == (matched.lstrip("0") or "0")
    )


def _cited_coordinate_comparisons(ref: dict, msg: dict) -> list[dict]:
    """Compare parse-derived coordinates without influencing resolver decisions."""
    coordinates = ref.get("cited_coordinates")
    if not isinstance(coordinates, (list, tuple)):
        return []

    comparisons: list[dict] = []
    for coordinate in coordinates:
        if not isinstance(coordinate, dict):
            continue
        kind = coordinate.get("kind")
        field = _CITED_COORDINATE_FIELDS.get(kind)
        cited_value = coordinate.get("normalized_value")
        if field is None or not isinstance(cited_value, str) or not cited_value.strip():
            continue
        if (
            kind == "article_locator"
            and _uniform_prefixed_locator_range_parts(cited_value) is not None
        ):
            status, matched_value = _neutral_prefixed_range_comparison(
                cited_value, msg,
            )
            comparisons.append({
                "kind": kind,
                "cited_value": cited_value,
                "matched_value": matched_value,
                "status": status,
            })
            continue
        matched_value = msg.get(field)
        if kind == "elocator":
            registered_locator = msg.get("article-number")
            if registered_locator is not None and str(registered_locator).strip():
                matched_value = registered_locator
        elif kind == "article_number" and (
            matched_value is None or not str(matched_value).strip()
        ):
            # Older deposits store a complete numeric article locator as page.
            # A page range or partial endpoint cannot certify that identifier.
            page_locator = msg.get("page")
            if page_locator is not None and re.fullmatch(r"[0-9]+", str(page_locator).strip()):
                matched_value = page_locator
        if kind == "container" and isinstance(matched_value, list):
            matched_value = matched_value[0] if matched_value else None
        if matched_value is not None and not isinstance(matched_value, str):
            matched_value = str(matched_value)
        if matched_value is None or not matched_value.strip():
            status = "inconclusive"
            matched_value = None
        elif _coordinate_comparison_value(kind, cited_value) == _coordinate_comparison_value(kind, matched_value):
            status = "match"
        elif kind == "issue" and _supplement_against_bare_number(
            _coordinate_comparison_value(kind, cited_value),
            _coordinate_comparison_value(kind, matched_value),
        ):
            # A bare provider number neither confirms nor contradicts a supplement.
            status = "inconclusive"
        elif kind in {"issue", "volume"} and double_number_against_its_part(
            _coordinate_comparison_value(kind, cited_value),
            _coordinate_comparison_value(kind, matched_value),
        ):
            status = "inconclusive"
        elif kind == "container" and (_single_letters_joined(
            _coordinate_comparison_value(kind, cited_value)
        ) == _single_letters_joined(_coordinate_comparison_value(kind, matched_value))
                or listed_as_one_journal(cited_value, matched_value)):
            # "Proc Natl Acad Sci USA" is printed "... U S A" by NLM.
            status = "match"
        elif (
            kind == "article_page_range"
            and _same_printed_range_with_electronic_extension(
                _coordinate_comparison_value(kind, cited_value),
                _coordinate_comparison_value(kind, matched_value),
            )
        ):
            status = "match"
        elif (
            kind == "article_locator"
            and re.fullmatch(
                r"\d+", _coordinate_comparison_value(kind, cited_value)
            )
            and re.fullmatch(
                rf"{re.escape(_coordinate_comparison_value(kind, cited_value))}\s*-\s*\d+",
                _coordinate_comparison_value(kind, matched_value),
            )
        ):
            # A neutral scalar can be a page or an article number. Matching
            # the first page of a provider range is compatible, but cannot
            # establish which role the citation intended.
            status = "inconclusive"
        elif (
            kind in {"article_page_range", "chapter_page_range"}
            and (first_page := _first_page_of_impossible_range(
                _coordinate_comparison_value(kind, matched_value))).isdigit()
            and re.split(
                r"[-–—]", _coordinate_comparison_value(kind, cited_value), maxsplit=1
            )[0] == first_page
        ):
            # Crossref frequently records only an article's first page.  That
            # cannot contradict a cited range beginning on the same page, but
            # it also cannot corroborate the cited end page.
            status = "inconclusive"
        elif kind == "container" and _container_comparison_is_ambiguous(
            cited_value, matched_value
        ):
            status = "inconclusive"
        else:
            status = "mismatch"
        comparisons.append({
            "kind": kind,
            "cited_value": cited_value,
            "matched_value": matched_value,
            "status": status,
        })
    return comparisons

_TITLELESS_SURNAME_TOKEN = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"

_TITLELESS_ETAL_AUTHOR_PREFIX = re.compile(
    rf"\s*{_TITLELESS_SURNAME_TOKEN}(?:[ \t]+{_TITLELESS_SURNAME_TOKEN}){{0,2}},"
    r"\s*(?:[A-Za-z]\s*\.(?:\s*-\s*[A-Za-z]\s*\.)?)(?:\s*[A-Za-z]\s*\.){0,7}"
    r"\s+et\s+al\.\s*",
    re.IGNORECASE | re.UNICODE,
)

_TITLELESS_LOCATOR_KINDS = (
    "article_page_range", "elocator", "article_number", "article_locator",
)

_TITLELESS_DEFINITE_LOCATOR_KINDS = (
    "article_page_range", "elocator", "article_number",
)

def _source_spanned_coordinate(ref: dict, kind: str, raw: str) -> tuple[int, int] | None:
    """Return one coordinate span only when it still quotes its source text."""
    rows = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict) and item.get("kind") == kind
    ]
    if len(rows) != 1:
        return None
    row = rows[0]
    spans = row.get("spans")
    if not isinstance(spans, list) or len(spans) != 1 or not isinstance(spans[0], dict):
        return None
    start, end = spans[0].get("raw_start"), spans[0].get("raw_end")
    raw_value = row.get("raw_value")
    if (
        not isinstance(start, int) or isinstance(start, bool)
        or not isinstance(end, int) or isinstance(end, bool)
        or start < 0 or end <= start or end > len(raw)
        or not isinstance(raw_value, str) or raw[start:end] != raw_value
    ):
        return None
    normalized = " ".join(
        raw_value.replace("‐", "-").replace("‑", "-")
        .replace("‒", "-").replace("–", "-")
        .replace("—", "-").replace("−", "-").split()
    )
    if row.get("normalized_value") != normalized:
        return None
    return start, end

def _definite_locator_values_are_comparable(kind: str, cited: str, matched: str) -> bool:
    """Require the source and native values to have the same lexical locator role."""
    cited = cited.strip()
    matched = matched.strip()
    if kind == "article_number":
        return bool(re.fullmatch(r"[0-9]+", cited) and re.fullmatch(r"[0-9]+", matched))
    if kind == "elocator":
        cited_match = re.fullmatch(r"([A-Za-z]+)([0-9]+)", cited)
        matched_match = re.fullmatch(r"([A-Za-z]+)([0-9]+)", matched)
        return bool(
            cited_match is not None
            and matched_match is not None
            and cited_match[1] == matched_match[1]
            and len(cited_match[2]) == len(matched_match[2])
        )
    if kind == "article_page_range":
        normalized_cited = re.sub(r"[‐‑‒–—−]", "-", cited)
        normalized_matched = re.sub(r"[‐‑‒–—−]", "-", matched)
        for value in (normalized_cited, normalized_matched):
            compact = re.sub(r"\s+", "", value)
            if not re.fullmatch(r"[0-9]+-[0-9]+", compact):
                return False
            start, end = map(int, _expand_abbreviated_page_range(compact).split("-", maxsplit=1))
            if end < start:
                return False
        return True
    return False

def _punctuation_only_gap(value: str) -> bool:
    return bool(value) and all(
        character.isspace() or unicodedata.category(character).startswith("P")
        for character in value
    )

def _has_structurally_titleless_article_coordinates(ref: dict) -> bool:
    """Whether the parser proves an empty title before one source-spanned tuple.

    This intentionally uses raw coordinate spans to distinguish a genuinely
    titleless citation from a parser that failed to extract a literal title.
    """
    if not isinstance(ref, dict):
        return False
    raw = ref.get("raw_entry")
    if not isinstance(raw, str) or not raw:
        return False
    container = _source_spanned_coordinate(ref, "container", raw)
    volume = _source_spanned_coordinate(ref, "volume", raw)
    locator_rows = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict) and item.get("kind") in _TITLELESS_LOCATOR_KINDS
    ]
    if container is None or volume is None or len(locator_rows) != 1:
        return False
    locator_kind = locator_rows[0].get("kind")
    locator = _source_spanned_coordinate(ref, locator_kind, raw)
    if locator is None:
        return False
    container_start, container_end = container
    volume_start, volume_end = volume
    locator_start, locator_end = locator
    if not (container_start > 0 and container_end <= volume_start <= volume_end <= locator_start < locator_end):
        return False

    # Preserve the already-supported surname-first tuple route unchanged.
    # The parser certificate below is an additional source-closure proof for
    # given-first initialized heads and recognized repository annotations.
    author_prefix = raw[:container_start]
    legacy_author_closed = bool(_TITLELESS_ETAL_AUTHOR_PREFIX.fullmatch(author_prefix))
    if not legacy_author_closed:
        closed_end = _surname_first_author_list_end(author_prefix.rstrip())
        legacy_author_closed = closed_end == len(author_prefix.rstrip())
    if not re.fullmatch(r"\s*\.?\s+", raw[container_end:volume_start]):
        return False

    issue_rows = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict) and item.get("kind") == "issue"
    ]
    if len(issue_rows) > 1:
        return False
    if issue_rows:
        issue = _source_spanned_coordinate(ref, "issue", raw)
        if issue is None:
            return False
        issue_start, issue_end = issue
        if not (volume_end <= issue_start < issue_end <= locator_start):
            return False
        if not re.fullmatch(r"\s*\(\s*", raw[volume_end:issue_start]):
            return False
        if not re.fullmatch(r"\s*\)\s*[,;:]\s*", raw[issue_end:locator_start]):
            return False
    elif not re.fullmatch(r"\s*[,;:]\s*", raw[volume_end:locator_start]):
        return False

    legacy_tail = re.fullmatch(
        r"\s*[,.;]?\s*(?:\(\s*(\d{4})\s*\)|(\d{4}))\s*[.,;]?\s*",
        raw[locator_end:],
    )
    if legacy_tail is not None:
        literal_year = legacy_tail.group(1) or legacy_tail.group(2)
        if legacy_author_closed and str(ref.get("year") or "").strip() == literal_year:
            return True

    # Reuse the parser's closed-boundary certificate for titleless forms that
    # the legacy author/tail grammar does not represent. Import locally to avoid
    # coupling parser initialization to resolver initialization.
    try:
        from core.parse.parsing_common import _closed_journal_title_extent
    except ImportError:  # direct execution fallback
        from parse.parsing_common import _closed_journal_title_extent

    title_extent = _closed_journal_title_extent(
        raw, ref.get("year"), ref.get("cited_coordinates"),
    )
    return title_extent is not None and title_extent[0] is None

def _has_structurally_titled_article_coordinates(
    ref: dict, *, allow_generic_scalar: bool = False,
) -> bool:
    """Whether a literal title is bounded by a closed author head and full tuple."""
    if not isinstance(ref, dict) or ref.get("doi"):
        return False
    raw = ref.get("raw_entry")
    title = ref.get("title")
    if not isinstance(raw, str) or not raw or not isinstance(title, str) or not title.strip():
        return False
    title_pieces = re.split(r"\s+", title.strip())
    title_pattern = r"(?<!\w)" + r"\s+".join(
        re.escape(piece) for piece in title_pieces
    ) + r"(?!\w)"
    title_matches = list(re.finditer(title_pattern, raw))
    if len(title_matches) != 1:
        return False
    title_start, title_end = title_matches[0].span()

    # The parsed title must begin after a complete surname-first initialized
    # author list, with only citation punctuation between the two spans.
    author_prefix = raw[:title_start].rstrip()
    author_end = _surname_first_author_list_end(author_prefix)
    separators = r"[\s,.;:!?\"'“”‘’()]*"
    if (
        author_end is None
        or not re.fullmatch(separators, author_prefix[author_end:])
        or not re.fullmatch(separators, raw[len(author_prefix):title_start])
    ):
        return False

    coordinate_rows = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict)
    ]
    if any(item.get("kind") in {"chapter_page_range", "chapter_locator"}
           for item in coordinate_rows):
        return False
    containers = [item for item in coordinate_rows if item.get("kind") == "container"]
    volumes = [item for item in coordinate_rows if item.get("kind") == "volume"]
    locators = [
        item for item in coordinate_rows
        if item.get("kind") in _TITLELESS_LOCATOR_KINDS
    ]
    if (
        len(containers) != 1
        or len(volumes) != 1
        or len(locators) != 1
        or (
            locators[0].get("kind") not in _TITLELESS_DEFINITE_LOCATOR_KINDS
            and not (allow_generic_scalar and locators[0].get("kind") == "article_locator")
        )
    ):
        return False
    container = _source_spanned_coordinate(ref, "container", raw)
    volume = _source_spanned_coordinate(ref, "volume", raw)
    locator_kind = locators[0]["kind"]
    locator = _source_spanned_coordinate(ref, locator_kind, raw)
    if container is None or volume is None or locator is None:
        return False
    container_start, container_end = container
    volume_start, volume_end = volume
    locator_start, locator_end = locator
    if not (
        author_end <= title_start < title_end <= container_start
        and container_end <= volume_start <= volume_end <= locator_start < locator_end
        and re.fullmatch(separators, raw[title_end:container_start])
        and re.fullmatch(r"\s*\.?\s+", raw[container_end:volume_start])
    ):
        return False

    issue_rows = [item for item in coordinate_rows if item.get("kind") == "issue"]
    if len(issue_rows) > 1:
        return False
    if issue_rows:
        issue = _source_spanned_coordinate(ref, "issue", raw)
        if issue is None:
            return False
        issue_start, issue_end = issue
        if not (
            volume_end <= issue_start < issue_end <= locator_start
            and re.fullmatch(r"\s*\(\s*", raw[volume_end:issue_start])
            and re.fullmatch(r"\s*\)\s*[,;:]\s*", raw[issue_end:locator_start])
        ):
            return False
    elif not re.fullmatch(r"\s*[,;:]\s*", raw[volume_end:locator_start]):
        return False

    tail = re.fullmatch(
        r"\s*[,.;]?\s*(?:\(\s*(\d{4})\s*\)|(\d{4}))\s*[.,;]?\s*",
        raw[locator_end:],
    )
    if tail is None:
        return False
    literal_year = tail.group(1) or tail.group(2)
    return str(ref.get("year") or "").strip() == literal_year

def _source_container_gap_has_nonconflicting_full_extent(
    ref: dict, raw: str, container_span: tuple[int, int], profile: dict,
) -> bool:
    """Whether a partial container's full title-to-span text avoids mismatch.

    Only an unexplained title gap makes the full literal extent relevant. If
    that extent still contradicts the same populated metadata container, the
    original source-spanned suffix remains valid hard evidence.
    """
    title = ref.get("title")
    if not isinstance(title, str) or not title.strip():
        return False
    title_pieces = re.split(r"\s+", title.strip())
    title_pattern = r"(?<!\w)" + r"\s+".join(
        re.escape(piece) for piece in title_pieces
    ) + r"(?!\w)"
    matches = list(re.finditer(title_pattern, raw))
    if len(matches) != 1:
        return False
    title_end = matches[0].end()
    container_start, container_end = container_span
    if title_end > container_start:
        return False

    gap = raw[title_end:container_start]
    year = str(ref.get("year") or "").strip()
    if re.fullmatch(r"\d{4}", year):
        gap = re.sub(rf"(?<!\d){re.escape(year)}(?!\d)", " ", gap, count=1)
    has_unexplained_text = any(
        not character.isspace()
        and not unicodedata.category(character).startswith("P")
        for character in gap
    )
    if not has_unexplained_text:
        return False

    comparisons = [
        item for item in profile.get("coordinate_comparisons") or ()
        if isinstance(item, dict) and item.get("kind") == "container"
    ]
    if len(comparisons) != 1:
        return False
    matched_value = comparisons[0].get("matched_value")
    if not isinstance(matched_value, str) or not matched_value.strip():
        return False

    full_extent = raw[title_end:container_end]
    return (
        _coordinate_comparison_value("container", full_extent)
        == _coordinate_comparison_value("container", matched_value)
        or _container_comparison_is_ambiguous(full_extent, matched_value)
    )

def _metadata_candidate_has_complete_source_supported_article_coordinates(
    ref: dict, profile: dict | None,
) -> bool:
    """Require unique raw-spanned volume and complete article-locator matches."""
    if not isinstance(ref, dict) or not isinstance(profile, dict):
        return False
    raw = ref.get("raw_entry")
    if not isinstance(raw, str) or not raw:
        return False
    coordinates = [
        item for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict)
    ]
    volume_rows = [item for item in coordinates if item.get("kind") == "volume"]
    locator_rows = [
        item for item in coordinates
        if item.get("kind") in _TITLELESS_LOCATOR_KINDS
    ]
    if (
        len(volume_rows) != 1
        or len(locator_rows) != 1
        or locator_rows[0].get("kind") not in _TITLELESS_DEFINITE_LOCATOR_KINDS
    ):
        return False

    comparisons_by_kind: dict[str, list[dict]] = {}
    for item in profile.get("coordinate_comparisons") or ():
        if isinstance(item, dict) and isinstance(item.get("kind"), str):
            comparisons_by_kind.setdefault(item["kind"], []).append(item)

    for coordinate in (volume_rows[0], locator_rows[0]):
        kind = coordinate["kind"]
        if _source_spanned_coordinate(ref, kind, raw) is None:
            return False
        rows = comparisons_by_kind.get(kind, ())
        if len(rows) != 1:
            return False
        comparison = rows[0]
        matched_value = comparison.get("matched_value")
        if (
            comparison.get("status") != "match"
            or comparison.get("cited_value") != coordinate.get("normalized_value")
            or not isinstance(matched_value, str)
            or not matched_value.strip()
        ):
            return False
        recomputed = _cited_coordinate_comparisons(
            {"cited_coordinates": [coordinate]},
            {_CITED_COORDINATE_FIELDS[kind]: matched_value},
        )
        if (
            len(recomputed) != 1
            or recomputed[0].get("status") != "match"
            or recomputed[0].get("cited_value") != comparison.get("cited_value")
            or recomputed[0].get("matched_value") != matched_value
        ):
            return False
    return True
