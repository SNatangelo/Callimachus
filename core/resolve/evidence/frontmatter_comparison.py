"""Comparisons between a citation and a documented edition.

The registered records and the PDF must agree exactly with one another; a
citation may restyle capitalisation, add or omit a middle initial, or attach
the volume or ordinal to the series name. A cited venue names the documented
edition only through its own series names or an aligned abbreviation of them.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit

from core.resolve.matching.coordinates import _container_ordered_prefix_abbreviation
from . import doi_venue_observation as doi_venue
from . import proceedings_venue as venue


def _known_normalized_text(value):
    if not isinstance(value, str) or not value:
        return None
    for char in value:
        category = unicodedata.category(char)
        if char == "\ufffd" or category in {"Cf", "Cs", "Co", "Cn"}:
            return None
        if category == "Cc" and not char.isspace():
            return None
    return " ".join(unicodedata.normalize("NFC", value).split())


def _same_frontmatter_title(left, right):
    left_text, right_text = _known_normalized_text(left), _known_normalized_text(right)
    if not left_text or not right_text or left_text != right_text:
        return False
    from core.resolve.matching.titles import _titles_exactly_match

    return _titles_exactly_match(left_text, right_text, allow_joined=False)


def _same_complete_author_lists(left, right):
    if (type(left) not in {list, tuple} or type(right) not in {list, tuple}
            or not left or len(left) != len(right)
            or any(_known_normalized_text(name) is None for name in (*left, *right))
            or not venue._author_lists_compatible(left, right)):
        return False
    left_tokens = [venue._author_tokens(name) for name in left]
    right_tokens = [venue._author_tokens(name) for name in right]
    return bool(
        all(tokens is not None for tokens in left_tokens + right_tokens)
        and left_tokens == right_tokens
    )


def _same_cited_title(cited, recorded):
    """A citation may restyle a title's capitalisation; the words must agree."""
    cited_text, recorded_text = _known_normalized_text(cited), _known_normalized_text(recorded)
    return bool(cited_text and recorded_text) and _same_frontmatter_title(
        cited_text.casefold(), recorded_text.casefold(),
    )


def _without_middle_initials(tokens):
    middle = tokens[1:-1]
    initials = tuple(token for token in middle if len(token.rstrip(".")) == 1)
    return (tokens[0], *(token for token in middle if token not in initials), tokens[-1]), initials


def _same_cited_author_lists(cited, recorded):
    """A citation may add or omit a middle initial; a different initial is another name."""
    if _same_complete_author_lists(cited, recorded):
        return True
    if (type(cited) not in {list, tuple} or type(recorded) not in {list, tuple}
            or not cited or len(cited) != len(recorded)
            or any(_known_normalized_text(name) is None for name in (*cited, *recorded))):
        return False
    for left, right in zip(cited, recorded):
        left_tokens, right_tokens = venue._author_tokens(left), venue._author_tokens(right)
        if left_tokens is None or right_tokens is None:
            return False
        left_core, left_initials = _without_middle_initials(left_tokens)
        right_core, right_initials = _without_middle_initials(right_tokens)
        if left_core != right_core or (
            left_initials and right_initials and left_initials != right_initials
        ):
            return False
    return True


def _cited_neurips_series(cited_venue):
    """Drop the volume or ordinal a citation attaches to the NeurIPS series name."""
    text = re.sub(r"\b\d+(?:st|nd|rd|th)?\b", " ", str(cited_venue or ""))
    return " ".join(text.split())


# PMLR is the container of the proceedings it publishes.
_PMLR_NAMES = frozenset({("pmlr",), ("machine", "learning", "research")})


def cited_venue_names_documented_edition(cited_venue, documented_venue, publication_url):
    """Whether the cited venue names the documented edition's own series.

    A different conference, journal, workshop or repository sharing a few
    words with the documented series does not name it.
    """
    series = _cited_neurips_series(cited_venue)
    cited_words = doi_venue._edition_tokens(series)
    documented_words = doi_venue._edition_tokens(str(documented_venue or ""))
    if not cited_words or not documented_words:
        return False
    if (cited_words == documented_words
            or doi_venue._shares_series(series, {documented_venue})
            or _container_ordered_prefix_abbreviation(cited_words, documented_words)
            or doi_venue._aligned_initial_abbreviation(cited_words, documented_words)):
        return True
    host = urlsplit(str(publication_url or "")).hostname
    return host == "proceedings.mlr.press" and tuple(cited_words) in _PMLR_NAMES
