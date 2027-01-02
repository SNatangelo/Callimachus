"""When a cited year that differs from a record's year is still not a contradiction.

The record's year (print first) is not its only date: a work published online in
2019 and in print in 2020 is correctly cited as either year. A cited year equal
to one of the record's own publication dates is therefore never a year conflict,
whatever Parse made of the author or title (those fields are judged apart).

A conference paper is commonly cited by its event year while the proceedings
appear a year later. That one-year allowance is an inference, not a record date,
so it needs the record itself to be a conference item (its type or container,
never words in the citation) and the citation's author and title to agree.

A preprint record (type ``posted-content``, as arXiv observations are) is
commonly cited by the year of its later published version: a cited year one
after the preprint year is explained the same way, never one before it.
"""
from __future__ import annotations
from ..word_lists import word_list

_PUBLICATION_DATE_KEYS = ("published-print", "published-online", "published", "issued")
_CONFERENCE_MARKERS = word_list("venue_words", "meeting_words")
_CONFERENCE_TITLE_SCORE = 0.85


def record_publication_years(msg: dict) -> frozenset[int]:
    """The years of the record's own publication dates (not its deposit date)."""
    years = set()
    for key in _PUBLICATION_DATE_KEYS:
        value = msg.get(key)
        parts = value.get("date-parts") if isinstance(value, dict) else None
        if isinstance(parts, (list, tuple)) and parts and isinstance(parts[0], (list, tuple)) and parts[0]:
            try:
                years.add(int(parts[0][0]))
            except (TypeError, ValueError):
                continue
    return frozenset(years)


def record_is_conference_item(msg: dict) -> bool:
    """Whether the record's type or container names a conference.

    A journal article is never a conference item: its container may carry a
    meeting word ("Proceedings of the National Academy of Sciences", "Annual
    Meeting Abstracts") without being the event's proceedings.
    """
    if str(msg.get("type") or "").casefold() in {"journal-article", "posted-content"}:
        return False  # a preprint has its own one-year rule
    containers = msg.get("container-title") or []
    if isinstance(containers, str):
        containers = [containers]
    blob = " ".join(str(value or "") for value in (msg.get("type"), *containers)).casefold()
    return any(marker in blob for marker in _CONFERENCE_MARKERS)


def year_mismatch_is_plausible(
    cited_year: int, matched_year: int, msg: dict, *, author_match: bool, title_score: float | None,
) -> bool:
    """Whether a cited year that differs from ``matched_year`` is explained by the record.

    ``matched_year`` only says which year the citation was compared with; the
    one-year allowance reads the record's publication dates alone, never a
    deposit-derived year.
    """
    if cited_year == matched_year:
        return False
    record_years = record_publication_years(msg)
    if cited_year in record_years:
        return True
    explained_by_record = (
        record_is_conference_item(msg)
        and any(abs(cited_year - year) <= 1 for year in record_years)
    ) or (
        str(msg.get("type") or "").casefold() == "posted-content"
        and any(cited_year - year == 1 for year in record_years)
    )
    return bool(
        explained_by_record
        and author_match
        and title_score is not None
        and title_score >= _CONFERENCE_TITLE_SCORE
    )
