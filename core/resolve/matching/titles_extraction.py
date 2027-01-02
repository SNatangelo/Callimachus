# core/resolve/matching/titles_extraction.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Cited-title extraction and degraded-title handling for raw bibliography entries."""

import re

try:
    from .. import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources

from .titles_scoring import (
    TITLE_MIN_TOKENS,
    _title_pair_tokens,
    _titles_exactly_match,
)
from ..word_lists import any_of, word_list


def _quoted_title_candidate_coverage(
    ref: dict, matched_title: str | None,
) -> tuple[float, float] | None:
    """Return coverage when a candidate title is nearly contained by an aligned quote."""
    quoted = quoted_title(ref.get("raw_entry"))
    if not quoted:
        return None
    cited_title = ref.get("title") or _article_title_candidate(ref)
    if not _titles_exactly_match(quoted, cited_title):
        return None
    quoted_tokens, candidate_tokens = _title_pair_tokens(quoted, matched_title)
    if (
        len(quoted_tokens) < TITLE_MIN_TOKENS
        or len(candidate_tokens) < TITLE_MIN_TOKENS
    ):
        return None
    if _titles_exactly_match(matched_title, quoted):
        # Preserve punctuation-only and OCR-joined exact-title matches.
        return 1.0, 1.0
    shared = len(quoted_tokens & candidate_tokens)
    candidate_coverage = shared / len(candidate_tokens)
    if candidate_coverage < 0.95:
        return None
    return candidate_coverage, shared / len(quoted_tokens)


_QUOTED_TITLE_RE = re.compile(r"[\"“]([^\"”]{6,})[\"”]")

# A locator is not a title.  When a parser leaves the entry's link or DOI in the
# title field, searching on it asks an index to match a work by its address.
# Twin of sources.LOCATOR_TITLE_RE, which asks the same question of the same field
# for the identity probe; they cannot share one definition because sources reaches
# this module through core.fetch, so keep the two in step by hand.


_LOCATOR_TITLE_RE = re.compile(r"^(?:https?://|www\.|doi:|10\.\d{4,9}/)", re.IGNORECASE)

# Function words that never open a cited title but very often open the fragment
# an extractor cut out of the middle of one.  Deliberately closed and small: a
# lowercase content word ("de novo assembly ...", "eLife ...") stays allowed.


_OPENS_MID_PHRASE_RE = re.compile(
    rf"^(?:{any_of(word_list('title_words', 'title_cannot_open_with'))})\b",
)


def _parsed_title_span_from_raw_entry(ref: dict) -> str | None:
    """Return a parser-grounded title slice, never an author/venue prefix."""
    raw = ref.get("raw_entry")
    parse = ref.get("bibliographic_parse")
    fields = parse.get("fields") if isinstance(parse, dict) else None
    title = fields.get("title") if isinstance(fields, dict) else None
    spans = title.get("spans") if isinstance(title, dict) else None
    if not isinstance(raw, str) or not isinstance(spans, list):
        return None
    for span in spans:
        if not isinstance(span, dict):
            continue
        start = span.get("start", span.get("raw_start"))
        end = span.get("end", span.get("raw_end"))
        raw_value = span.get("raw_value")
        if (
            type(start) is not int
            or type(end) is not int
            or start < 0
            or end <= start
            or end > len(raw)
            or not isinstance(raw_value, str)
            or not raw_value
            or raw[start:end] != raw_value
        ):
            continue
        return raw_value
    return None


def quoted_title(raw_entry: str | None) -> str | None:
    """The title an entry prints verbatim in quotes, if it prints one.

    Kept separate from the wider candidate search below because this one answer is
    quotable evidence -- the citation's own words -- while the heuristics that
    follow are query hints.  The identity probe needs the former: a yardstick it
    can hold a document against must come from the citation, and on this corpus
    the looser paths sometimes return an author block ("Peter Rosendorff and
    Helen V") which would confirm the wrong document just as readily.
    """
    raw = re.sub(r"[{}]", "", str(raw_entry or ""))
    found = _QUOTED_TITLE_RE.search(raw)
    if not found:
        return None
    candidate = found.group(1).strip().rstrip(".,;")
    if len(_sources._tokens(candidate)) < TITLE_MIN_TOKENS:
        return None
    return candidate


def _short_quoted_title_identifier_fallback_match(
    ref: dict,
    matched_title: str | None,
    metadata_match: dict | None,
    *,
    identifier_fallback: bool,
) -> bool:
    """Corroborate a short quoted title only after a hard identifier failure.

    Three-word article titles are too noisy for the normal token-overlap policy:
    prose footnotes quote phrases of the same size.  In the identifier-fallback
    path only, the citation can nevertheless identify the work when four
    independent fields agree exactly: the quoted title is an ordered prefix of
    the indexed title, the first author is identical, the indexed container is
    printed in the citation, and the indexed year is within one year of the cited
    year.  Requiring the caller to state the fallback context keeps ordinary
    metadata discovery unchanged and fail-closed.
    """
    if identifier_fallback is not True or not isinstance(metadata_match, dict):
        return False
    raw = re.sub(r"[{}]", "", str(ref.get("raw_entry") or ""))
    found = _QUOTED_TITLE_RE.search(raw)
    if not found:
        return False
    quoted = found.group(1).strip().rstrip(".,;")
    if len(_sources._tokens(quoted)) < 3:
        return False

    def _ordered_words(value: str | None) -> list[str]:
        return _sources._WORD.findall(_sources._norm(str(value or "")))

    quoted_words = _ordered_words(quoted)
    matched_words = _ordered_words(matched_title)
    if not quoted_words or matched_words[:len(quoted_words)] != quoted_words:
        return False

    cited_author = str(metadata_match.get("cited_first_author") or "").strip().casefold()
    matched_author = str(metadata_match.get("matched_first_author") or "").strip().casefold()
    if (metadata_match.get("author_match") is not True
            or not cited_author or cited_author != matched_author):
        return False

    venue_words = _ordered_words(metadata_match.get("matched_venue"))
    raw_words = _ordered_words(raw)
    if not venue_words or not any(
        raw_words[index:index + len(venue_words)] == venue_words
        for index in range(len(raw_words) - len(venue_words) + 1)
    ):
        return False

    cited_year = ref.get("year")
    matched_year = metadata_match.get("matched_year")
    try:
        return cited_year is not None and matched_year is not None and abs(
            int(cited_year) - int(matched_year)
        ) <= 1
    except (TypeError, ValueError):
        return False


_VANCOUVER_BARE_INITIAL_AUTHOR_ITEM = (
    r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’-]+"
    r"(?:\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÿ'’-]+){0,2}"
    r"\s+(?:[A-Z](?:\s+[A-Z]){0,3}|[A-Z]{2,4})"
)


def _article_title_candidate(ref: dict) -> str | None:
    """Best-effort title candidate from a prose bibliography entry."""
    title = ref.get("title")
    if title and not _degraded_title(title):
        # Strip LaTeX braces from titles parsed from .bib / thebibliography
        title = re.sub(r"[{}]", "", title)
        return _repair_interleaved_title(title, ref.get("raw_entry"))
    raw = ref.get("raw_entry") or ""
    if not raw:
        return None
    raw = re.sub(r"[{}]", "", raw)
    # An entry that prints its title in quotes carries it verbatim, so prefer that
    # over anything reconstructed from punctuation.  This is the recovery path for
    # a parsed title that came out unusable: an author-year bibliography whose
    # author block leaked into the field ("and Sebastian, J") still has
    # "Toward a framework for preparing leaders for social justice" right there.
    quoted = quoted_title(raw)
    if quoted:
        return quoted
    # A raw fallback is a query hint only.  Matching still passes through the
    # normal title/author/year profile, so this cannot manufacture a DOI or
    # turn a weak candidate into a resolved work.
    initial_title = _raw_title_fallback(raw)
    if initial_title:
        return initial_title
    parts = [p.strip(" ,;") for p in re.split(r"\.\s+", raw) if p.strip(" ,;")]
    cited_year = ref.get("year")
    cited_year_text = (
        str(cited_year).strip()
        if isinstance(cited_year, (int, str)) and not isinstance(cited_year, bool)
        else ""
    )
    if (
        len(parts) == 2
        and re.fullmatch(r"(?:19|20)\d{2}", cited_year_text)
        and re.fullmatch(
            rf"{_VANCOUVER_BARE_INITIAL_AUTHOR_ITEM}"
            rf"(?:,\s*{_VANCOUVER_BARE_INITIAL_AUTHOR_ITEM})+",
            parts[0],
        )
    ):
        terminal_title_year = re.fullmatch(
            r"(?P<title>.+?)\s+(?P<year>(?:19|20)\d{2})\.", parts[1],
        )
        if terminal_title_year and terminal_title_year.group("year") == cited_year_text:
            candidate = terminal_title_year.group("title").strip(" ,;")
            if (
                len(_sources._tokens(candidate)) >= TITLE_MIN_TOKENS
                and not _degraded_title(candidate)
            ):
                return candidate
    # In common Vancouver-ish entries: authors. title. journal. year...
    # A ". " split shatters multi-initial author names ("A. M.", "L. M."), so in a
    # Nature-style entry with many authors the title lands several parts out — well
    # past a fixed 3-part window.  Scan further, skipping author fragments: a part
    # carrying two or more standalone initials ("M., Phillippy, A", "T. & Aluru, S")
    # is an author-block remnant, never the title.  One initial is allowed so a
    # genuine title like "E. coli genome dynamics ..." survives.
    for part in parts[1:8]:
        if part.lower() in {"et al", "et al."} or part.startswith(("&", ".", ",")):
            continue
        if len(re.findall(r"(?<![A-Za-z])[A-Z]\.?(?![A-Za-z])", part)) >= 2:
            continue
        if re.search(r"\b\d{1,4}\s*,\s*(?:e?\d+)(?:\s*[–—-]\s*\d+)?\b", part):
            continue
        toks = _sources._tokens(part)
        if len(toks) >= 3 and not re.search(r"\b(19|20)\d{2}\b", part):
            return part
    return None

# Abbreviations that accompany a number in a locator and never stand as a title's
# own vocabulary.  An addition here can only discard a field that has no other word
# in it, which bounds the risk, but keep the set to locator shorthand: "no", "nos"
# and "p" are the ones this corpus needs, the rest are their ordinary companions.


_LOCATOR_ONLY_WORDS = frozenset(word_list("title_words", "words_of_volume_and_pages"))


def _only_locator_words(clean: str) -> bool:
    """True when the field carries no word of its own beyond locator shorthand."""
    if not clean:
        return False
    words = re.findall(r"[A-Za-zÀ-ÿ]{2,}", clean)
    return all(word.lower() in _LOCATOR_ONLY_WORDS for word in words)


def _degraded_title(title: str | None) -> bool:
    clean = str(title or "").strip()
    return bool(
        not clean
        or clean.lower() in {"et al", "et al."}
        or clean.startswith(("&", ".", ","))
        # A candidate opening on a lowercase function word is a phrase the
        # extractor entered midway, not a title: the venue tail of a law-review
        # note ("2017 Int'l Conf. on Software Sec." -> "on Software Sec"), the
        # continuation of an author block ("and Young, M.D"), or a quoted gloss
        # from a parenthetical ("the law of nature and nations").  Searching on
        # one finds whatever shares those few words - a JOSS paper on a Python
        # simulation library was stored as the full text of an IEEE paper on the
        # Mirai botnet, the two sharing only an author surname.  Style always
        # capitalises a real title's first word, so this costs nothing.
        or _OPENS_MID_PHRASE_RE.match(clean) is not None
        # The link or DOI left in the title field: an address, not a title.  One
        # entry reached Crossref with "https://doi.org/10.1111/ anti.12579" as its
        # search key, and the field then travelled into the manifest as the work's
        # identity.  Its real title, "Smuggling, Trafficking, and Extortion ...",
        # was printed in quotes in the same entry.
        or _LOCATOR_TITLE_RE.match(clean) is not None
        # A parser can retain only the venue tail (``Journal ... 69, 99-118``).
        # It is useful source text, but not a safe title query when the raw
        # entry still contains a title after the author initials.
        or re.search(
            r"\b(?:journal|proceedings)\b.*\b\d{1,4}\s*[,;:]\s*(?:e?\d+)",
            clean,
            re.I,
        ) is not None
        or re.search(r"\b\d{1,4}\s*,\s*(?:e?\d+)(?:\s*[–—-]\s*\d+)?\b", clean) is not None
        # Nothing but a locator: volume, issue, page span, or a statute section
        # ("40 No", "43 Nos 3/4, p", "1: 95-115", "V, SS 3-4").  The patterns above
        # catch a locator that trails a venue or an address, not one standing alone,
        # so these reached the indexes as the search key -- and an index always
        # answers something.  Two real jea references were resolved to "* Writing"
        # and "2. Green Chemistry: Progress and Barriers" this way, then reported as
        # suspected fabrications: the gravest verdict here, earned by searching for a
        # volume number.  A field carrying no word of its own beyond those
        # abbreviations cannot be a title, while one real word keeps it ("BERT").
        or _only_locator_words(clean)
    )


def _raw_title_fallback(raw: str) -> str | None:
    """Conservative raw-entry title fallback for lost Vancouver boundaries."""
    pattern = re.compile(
        r"(?:\b[A-Z]\.\s*){2,4}(?:et al\.\s*)?"
        r"(?P<title>(?:(?:A|An|The)(?:\s+[^.!?]+)?|[A-Z][a-z][^.!?]*?))\."
    )
    for match in pattern.finditer(raw):
        candidate = match.group("title").strip(" ,;")
        if (
            len(_sources._tokens(candidate)) >= TITLE_MIN_TOKENS
            and not re.match(r"^[A-Z][a-zÀ-ÿ'’-]+,\s+[A-Z][a-zÀ-ÿ'’-]+", candidate)
            and not re.match(
                r"^[A-Z][a-zÀ-ÿ'’-]+\s+[A-Z][a-zÀ-ÿ'’-]+,\s+(?:and|&)",
                candidate,
                re.I,
            )
        ):
            return candidate
    return None


def _repair_interleaved_title(title: str, raw_entry: str | None) -> str:
    """Repair a narrowly evidenced two-column venue insertion.

    ICLR references can be extracted as ``... and In International Conference
    on Learning hardware`` while ``Representations`` lands on the following
    line.  Removing that known venue fragment restores the paper title without
    attempting a general parser rewrite inside the resolver.
    """
    if not re.search(r"\bRepresentations\b", str(raw_entry or ""), re.I):
        return title
    split_word = re.match(
        r"^(?P<head>.*?)(?P<prefix>[A-Za-z]{3,})In\s+International\s+"
        r"Conference\s+on\s+Learning\s+(?P<tail>[A-Za-z]+)\s*$",
        title,
        re.I,
    )
    if split_word:
        repaired_word = f"{split_word.group('prefix')}{split_word.group('tail')}"
        if repaired_word.lower() == "representations":
            return f"{split_word.group('head')}{repaired_word}".strip()

    match = re.search(
        r"\s+In\s+International\s+Conference\s+on\s+Learning\s+"
        r"(?P<tail>[a-z][\w-]*)\s*$",
        title,
        re.I,
    )
    if not match:
        return title
    return f"{title[:match.start()].rstrip()} {match.group('tail')}".strip()


def _article_like_resolution_candidate(ref: dict) -> bool:
    """Permit article metadata search without replacing an explicit cited URL."""
    # Generic cited URLs stay the acquisition target. A literal publisher
    # article URI can still reach the existing independently validated PII proof.
    if ref.get("url"):
        from ..evidence.publisher_uri import _publisher_literal_article_uri

        literal_uri = _publisher_literal_article_uri(ref)
        if literal_uri is None or literal_uri[0] != ref["url"]:
            return False
    if ref.get("source_type") != "book":
        return bool(_article_title_candidate(ref))
    if ref.get("isbn") or not _article_title_candidate(ref):
        return False
    text = " ".join(
        str(ref.get(key) or "")
        for key in ("title", "venue", "journal", "raw_entry")
    ).lower()
    if re.search(
        r"\b(?:proceedings?|conference|workshop|symposium|colloquium|congress)\b",
        text,
    ):
        return True
    # Proceedings chapters are often parsed as books even without the word
    # "proceedings".  An explicit "In <volume>, pages N-M" plus an academic
    # publisher is sufficiently narrow to permit article/chapter discovery.
    return bool(
        re.search(r"\bin\s+[^.\n]{1,160},\s+pages?\s+\d", text)
        and re.search(r"\b(?:springer|elsevier|wiley|acm|ieee)\b", text)
    )
