"""Which OpenAlex records answer a title search for a citation with a year."""

from __future__ import annotations

import urllib.error
from collections.abc import Callable

ROWS = 25


def records_for_title(
    year: int | None, ask: Callable[[int | None, int], tuple[list[dict], bool]],
) -> tuple[list[dict], bool, bool]:
    """Return the records, whether all are of the cited year, and completeness.

    ``ask(year, rows)`` returns records in relevance order and whether they are
    every match. One search serves both questions: the works of the cited year
    come first, then the best matches of any year. The year is asked for only
    when more works match the title than were returned. A refusal is the
    caller's to handle; a year search lost otherwise leaves the search incomplete.
    """
    if year is None:
        return ask(None, 3)[0], False, True
    any_year, all_returned = ask(None, ROWS)
    same_year = [
        record for record in any_year
        if str(record.get("publication_year")) == str(year)
    ][:3]
    complete = True
    if len(same_year) < 3 and not all_returned:
        try:
            same_year = ask(year, 3)[0]
        except urllib.error.HTTPError:
            raise
        except Exception:
            complete = False
    if len(same_year) >= 3:
        return same_year, True, complete
    seen_ids = {record.get("id") for record in same_year}
    others = [record for record in any_year[:3] if record.get("id") not in seen_ids]
    return (same_year + others)[:5], False, complete
