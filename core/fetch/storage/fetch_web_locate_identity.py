# core/fetch/storage/fetch_web_locate_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""How far a document found by web search may stand in for the cited work."""

from __future__ import annotations

import re
import unicodedata

from core.parse.parser_text import bibliography_heading_re
from core.fetch.storage.fetch_ids import _normalise_doi, _resolve_has_hard_identity_conflict
from core.resolve import sources as _sources
from core.resolve.sources_identity_probe import (
    DOCUMENT_IDENTITY_HEAD_CHARS, _contains_doi, _surname_phrase_in_text,
)
from core.resolve.sources_identity_text import (
    _BIBLIOGRAPHY_HEADING_RE, _identity_bibliography_headings, _identity_comparison_phrase, _norm,
)
from core.resolve.sources_identity_titles import _first_author_surname

ORIGIN = "websearch_locate"
CAPPED_STATUS = "externally_corroborated_text"
_CITATION_TITLES = {"citation", "citation_quoted", "citation_raw_entry"}
_YEAR_RE = re.compile(r"(?<!\d)(?:1[6-9]|20)\d{2}(?!\d)")
_LISTING_WINDOW_CHARS = 800
_LISTING_DATED_LINES = 4
# A paper prints little above its own title: a journal line, an arXiv stamp, the
# publisher's banner.
_LINES_ABOVE_TITLE = 8
_LINES_BELOW_TITLE = 10
# Where the title block of a paper ends: years beyond it are citations in prose.
_BODY_START_RE = re.compile(
    r"^[^\w\n]*(?:\d{1,2}[^\w\n]+)?(?:(?:abstract|a b s t r a c t|introduction)\b"
    r"|summary(?=[^\w\n]*$|\s*[:.\u2014]))",  # not "Summary by Jane Critic"
    re.IGNORECASE | re.MULTILINE,
)
# The heading only the paper itself prints, also spaced out: "a b s t r a c t".
_ABSTRACT_RE = re.compile(r"^[^\w\n]*(?:abstract|a b s t r a c t)\b", re.IGNORECASE | re.MULTILINE)
# A paper's own dates, which also come several in a row.
_HISTORY_RE = re.compile(
    r"\b(?:received|revised|accepted|published|submitted|available online|copyright|arxiv)\b|\u00a9",
    re.IGNORECASE,
)
# A notice on its own line, not the tail of an entry in a list of references
# ("arXiv preprint arXiv:1412.1234, 2014"). arXiv prints "arXiv:ID [subject] date",
# or "arXiv:ID date" on its oldest papers.
_NOTICE_RE = re.compile(
    r"\W*(?:(?:(?:manuscript|article|first)\s+)?"
    r"(?:received|revised|accepted|published|submitted|available online|copyright)\b"
    r"|\u00a9|arxiv:\S+\s*(?:\[|\d{1,2} [a-z]{3}))", re.IGNORECASE,
)
_COPYRIGHT_RE = re.compile(r"\W*(?:copyright\W+(?:c\W+)?\d{4}|\u00a9\W*(?:copyright\W+)?\d{4})", re.IGNORECASE)
# When a copy was taken, not when the work appeared.
_COPY_DATE_RE = re.compile(r"\b(?:downloaded|accessed|retrieved|printed)\b", re.IGNORECASE)
# Words by which a document says it is something other than the paper it names.
_OTHER_DOCUMENT_RE = re.compile(
    r"\b(?:book review|reviewed by|an? (?:\w+ )?review of|review of the|bibliography|errat(?:um|a)|corrigend(?:um|a)"
    r"|correction|retraction|comment(?:ary|s)? on|reply|response to|slides|presented by|lecture"
    r"|seminar|tutorial|reading (?:group|list)|week \d+|discussion questions|syllabus|translat(?:ed|ion)"
    r"|edition|thesis|dissertation|table of contents|in this issue|poster|notes on|summary of)\b",
    re.IGNORECASE,
)
# These too, unless the citation prints them, as a thesis or a journal name may.
_ABOUT_WORK_RE = re.compile(
    r"\b(?:critique|critical appraisal|commentary(?!\W*$)|summary|digest|notes|talk|present(?:ation|er)|discussant|scribe"
    r"|blog|homework|assignment|handout|course|class(?!\.)|quiz|exam|explained|annotated|excerpt|abridged"
    r"|journal club|(?:reading|study|book) (?:club|guide|response)|lab meeting|report (?:on|by)"
    r"|review by|reviewed for|(?:paper|article) review)\b",
    re.IGNORECASE,
)
# Above the title "Review" and "Commentary" are kinds of article, "Hinton et al." a running head.
_BELOW_BYLINE_RE = re.compile(r"\b(?:et al|review|commentary|\d+\s*pp(?!\.?\s*\d))\b", re.IGNORECASE)
_KEYWORDS_RE = re.compile(r"\W*key\s?words\b", re.IGNORECASE)
_SUPPLEMENT_RE = re.compile(
    r"\b(?:supporting information|supplement(?:ary|al)?|appendix)\b", re.IGNORECASE,
)
_TITLE_BLOCK_LINES = 30
# A summary, a handout or a referee file opens with the work's title and authors too, under
# labels no list can hold in every language. What it usually lacks is the length of a whole
# paper, about five printed pages. The years it cites do not count: a proof cites few.
_BODY_CHARS = 15_000
_RUNNING_WORDS = 25
# What makes a line one of a list of works or a catalogue entry.
_ISBN_RE = re.compile(r"\W*ISBN\b", re.IGNORECASE)
_NAME_PARTICLES = {"de", "van", "von", "der", "den", "da", "di", "del", "la", "le"}
# "Follow the leader if you can, by Steven de Rooij": a whole entry on one line.
_TITLE_BY_RE = re.compile(r"\S.{8,}?,\s*(?i:by)\s+(.+?)\.?")
_ENTRY_RUN_LINES = 3
_ENTRY_RUN_WORDS = 12
# An affiliation under the authors, which stacks like the lines of a list.
_INSTITUTION_RE = re.compile(
    r"\b(?:universit\w*|department|dept|institute|school|faculty|college|laborator(?:y|ies))\b",
    re.IGNORECASE,
)
# Zenodo and figshare: a version and the work's own DOI share their registrant.
_DEPOSIT_PREFIXES = {"10.5281", "10.6084"}
_PAGES_RE = re.compile(r"\W*(?:pp?\.\s*)?\d+(?:\s*[-\u2013]\s*\d+)?\W*")
# A DOI broken by the layout: after its slash, or before the rest of its suffix.
_DOI_WRAP_RE = re.compile(
    r"(10\.\d{4,9}/(?:\S*[-_./])?)(?:(?<=/)[ \t]+|[ \t]*\n[ \t]*)(?=\d|[a-z][\w-]*\.\d)"
)
_DOI_RE = re.compile(r"10\.\d{4,}/[^\s,;]+")
# Text that extraction glued after a DOI: a word, or a mark no DOI goes on with.
# Digits, or a separator and more, may be another work's DOI.
_GLUED_RE = re.compile(r"[^\W\d_]{3}|[|\[\]{}\"\u00a9\u2022*\u2020\u2021\u2013\u2014]")
# Words that introduce a DOI of something else: data, code, a supplement, a related work.
_OTHER_DOI_RE = re.compile(
    r"\b(?:code|data(?:set)?s?|software|repository|related|companion|see|supporting information"
    r"|supporting material|supplement(?:ary|al)?)\b", re.IGNORECASE,
)
_DOI_LABEL_RE = re.compile(r"(?:https?://)?(?:dx\.)?doi\.org/|\bdoi\b|\W", re.IGNORECASE)
_NUMBERED_ENTRY_RE = re.compile(r"\[\s*\d+\s*\]|^\d{1,3}\.\s+[A-Z]")
# Digits that only look like a year: arXiv numbers, DOIs, page ranges.
_NUMBER_RE = re.compile(
    r"\b\d{4}\.\d{4,5}(?:v\d+)?\b|\b10\.\d{4,}/\S+|\bpp?\.?\s*\d+\s*[-\u2013]\s*\d+|\b(?!\d{4}-\d{2}-\d{2}\b)\d+\s*[-\u2013]\s*\d+\b",
    re.IGNORECASE,
)


# Scripts that run words together, so nothing marks where a title starts or ends.
_UNSPACED_RE = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3005-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
    "\uac00-\ud7af\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff]"
)
_HYPHEN = r"[-\u2010\u00ad](?:[ \t]*\r?\n[ \t]*)?"
_GOES_BEFORE_RE = re.compile(rf"[^\W_]{_HYPHEN}\Z")
_GOES_AFTER_RE = re.compile(rf"{_HYPHEN}[^\W_]")
# A footnote mark that extraction glued to the last word.
_MARK_RE = re.compile(r"\d{1,2}(?![^\W_])")


def _is_word_char(char: str) -> bool:
    return unicodedata.category(char)[0] in "LNM" and not _UNSPACED_RE.match(char)


def _is_bounded(head: str, match: re.Match) -> bool:
    """Whether the match starts and ends a word: not "art of war" in "part of warming"."""
    start, end = match.span()
    if _is_word_char(head[start]) and (
        start and _is_word_char(head[start - 1])
        or _GOES_BEFORE_RE.search(head, max(0, start - 16), start)
    ):
        return False
    if not _is_word_char(head[end - 1]):
        return True
    if head[end - 1].isalpha() and _MARK_RE.match(head, end):
        return True
    return not (end < len(head) and _is_word_char(head[end]) or _GOES_AFTER_RE.match(head, end))


def _title_occurrences(title: str, head: str) -> list[re.Match]:
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", title or ""))
    if not words:
        return []
    pattern = re.compile(r"[\W_]+".join(map(re.escape, words)), re.IGNORECASE)
    found, at = [], 0
    while match := pattern.search(head, at):
        if _is_bounded(head, match):
            found.append(match)
            at = match.end()
        else:
            # A bounded occurrence may overlap one that is not.
            at = match.start() + 1
    return found


def _names_author(surname: str | None, text: str) -> bool:
    return _surname_phrase_in_text(_identity_comparison_phrase(surname or ""), text)


def _is_run_of_entries(following: str) -> bool:
    """Whether several separately dated lines follow, as in a list of works."""
    window = following[:_LISTING_WINDOW_CHARS]
    body = _BODY_START_RE.search(window)
    lines = (window[:body.start()] if body else window).split("\n")
    return sum(
        bool(_YEAR_RE.search(line)) and not _HISTORY_RE.search(line) for line in lines
    ) >= _LISTING_DATED_LINES


def _filled_lines(text: str) -> list[str]:
    return [line.strip() for line in text.split("\n") if line.strip()]


def _is_prose(line: str) -> bool:
    words = re.findall(r"[^\W\d_]+", line)
    return len(words) >= 8 and sum(word.islower() for word in words) > len(words) / 2


def _front_block(head: str, match: re.Match) -> tuple[list[str], list[str]]:
    """The lines above a title and those between it and the text of the paper."""
    below = head[match.end():].partition("\n")[2]
    body = _BODY_START_RE.search(below)
    lines = _filled_lines(below[:body.start()] if body else below)[:_LINES_BELOW_TITLE]
    prose = next((index for index, line in enumerate(lines) if _is_prose(line)), len(lines))
    return _filled_lines(head[:head.rfind("\n", 0, match.start()) + 1]), lines[:prose]


def _entry_words(entry: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+", _norm(entry)))


def _cited_word(word: str, cited: set[str]) -> bool:
    """Whether the citation prints the word, in full or abbreviated ("Mach")."""
    return any(
        word == other or min(len(word), len(other)) >= 3
        and (word.startswith(other) or other.startswith(word))
        for other in cited
    )


def _says_other_document(pattern: re.Pattern, lines: list[str], cited: set[str]) -> bool:
    """Whether a line calls the document something the citation does not.

    "American Economic Review" is excused by the cited journal; "Review: Jane
    Critic" is not, although that journal prints the word too.
    """
    for line in lines:
        line_words = re.findall(r"[^\W\d_]+", line.casefold())
        if _KEYWORDS_RE.match(line) or (
            # The cited journal itself: "Review of Economic Studies (2014) 81, 1-34".
            len(line_words) >= 3 and all(_cited_word(word, cited) for word in line_words)
        ):
            continue
        for found in pattern.finditer(line):
            words = re.findall(r"[^\W\d_]+", found.group(0).casefold())
            before = re.findall(r"[^\W\d_]+", line[:found.start()].casefold())[-1:]
            named = before + words if len(words) == 1 else words
            if len(named) < 2 or not all(_cited_word(word, cited) for word in named):
                return True
    return False


def _leads_byline(surname: str | None, line: str) -> bool:
    """Whether the first name on the line is the first author's."""
    first = re.split(r"[,;&\u00b7]|\band\b", re.sub(r"[\d*\u2020\u2021]", " ", line).strip(), maxsplit=1)[0]
    return len(first.split()) <= 5 and _names_author(surname, first)


def _prints_own_title(match: re.Match, surname: str | None, head: str, entry: str) -> bool:
    """Whether the document opens with this title and first author, as its own."""
    above, below = _front_block(head, match)
    if (
        len(above) > _LINES_ABOVE_TITLE or any(map(_is_prose, above))
        or not below or not _leads_byline(surname, below[0])
        or _SUPPLEMENT_RE.search("\n".join(above))
    ):
        return False
    # Words of the title excuse nothing: "Review by Jane" under "A review of ...".
    cited = _entry_words(entry.casefold().replace(match.group(0).casefold(), " "))
    if (
        re.search(r"\bet al\b", below[0], re.IGNORECASE)
        or _says_other_document(_ABOUT_WORK_RE, above + below[1:], cited)
        or _says_other_document(_BELOW_BYLINE_RE, below[1:], cited)
    ):
        return False
    lines = "\n".join((*above, *below))
    editors = re.findall(r"\bedited by\b.*", lines, re.IGNORECASE)
    if editors and not any(_names_author(surname, line) for line in editors):
        # Frontiers names the editor and the referees of the paper itself; a review
        # of an edited book names the cited editor.
        lines = re.sub(r"\breviewed by\b", " ", lines, flags=re.IGNORECASE)
    # A cited thesis or second edition rightly says that it is one.
    return all(
        found.group(0).casefold() in entry.casefold()
        for found in _OTHER_DOCUMENT_RE.finditer(lines)
    )


def _title_role(title: str, surname: str | None, head: str, entry: str = "") -> str:
    """How the head prints the cited title: ``own``, ``listed`` or ``unclear``.

    ``own`` is a title that opens the document, alone on its lines, with the
    first author leading the line below, as a paper prints its own. A reading
    list, a CV or a page of references prints it after the author on the same
    line, or before a run of other dated entries. Anything else is ``unclear``:
    a longer title that begins the same way, a review, an erratum, slides, a
    section of another paper, a title that is not one phrase in the text.
    """
    roles = set()
    for match in _title_occurrences(title, head):
        before = head[head.rfind("\n", 0, match.start()) + 1:match.start()]
        rest = head[match.end():].partition("\n")[0]
        if _is_run_of_entries(head[match.end():]) or _names_author(surname, before):
            roles.add("listed")
        elif (
            not re.search(r"\w", before) and not re.search(r"[^\W\d_]", rest)
            and _prints_own_title(match, surname, head, entry)
        ):
            return "own"
        else:
            roles.add("unclear")
    return "listed" if roles == {"listed"} else "unclear"


def _own_years(title: str, surname: str | None, head: str) -> set[str]:
    """Years the document gives itself: around its title, or in a dated notice.

    "Hinton et al., 2014" is a citation, and so is any year in running text.
    """
    lines = [line for line in head.split("\n") if _NOTICE_RE.match(line) and not _is_prose(line)]
    # A copyright line may name the author: "(c) 2014 Srivastava et al.".
    owned = [line for line in head.split("\n") if _COPYRIGHT_RE.match(line)]
    for match in _title_occurrences(title, head)[:1]:
        above, below = _front_block(head, match)
        lines += above + below
    return {
        year for line in (*owned, *(line for line in lines if not _names_author(surname, line)))
        if not _COPY_DATE_RE.search(line)
        for year in _YEAR_RE.findall(_NUMBER_RE.sub(" ", line))
    }


def _entries_follow(section: str) -> bool:
    """Whether dated or numbered entries stand under a heading, as in a list of works."""
    lines = _filled_lines(section[:_LISTING_WINDOW_CHARS])[:6]
    return any(
        _YEAR_RE.search(_NUMBER_RE.sub(" ", line))
        # The heading line itself may be numbered ("3. References").
        or (index and _NUMBERED_ENTRY_RE.search(line))
        for index, line in enumerate(lines)
    )


def _references_start(head: str, title: str) -> int:
    """Where the first list of references begins, or the end of *head*."""
    phrase = _identity_comparison_phrase(title)
    return min((
        match.start()
        for pattern in (_BIBLIOGRAPHY_HEADING_RE, bibliography_heading_re())
        for match in _identity_bibliography_headings(head, phrase, pattern)
        if _entries_follow(head[match.start():].lstrip())
    ), default=len(head))


def _prints_its_doi(head: str, dois: list[str]) -> bool:
    """Whether a line holds nothing but the cited DOI, as a paper prints its own.

    "Original: https://doi.org/..." and "MIT Press, 2014, doi:..." name another document.
    """
    for line in head.split("\n"):
        printed = re.fullmatch(
            r"\W*(?:digital object identifier\W*|doi\W*)?"
            r"(?:(?:https?://)?(?:[\w.-]+/)(?:cgi/)?(?:doi/)?(?:abs/|full/|pdf/)?)?(10\.\d{4,}/\S+?)[\s.,;]*",
            line, re.IGNORECASE,
        )
        if printed and _normalise_doi(printed.group(1)) in dois:
            return True
    return False


def _is_titled_entry(line: str) -> bool:
    """Whether a line is another work's title followed by its author."""
    found = _TITLE_BY_RE.fullmatch(line)
    return bool(found and _is_names(found.group(1)))


def _is_short_entry_line(line: str) -> bool:
    """Whether a line could be a name or a title of its own, as lists alternate them."""
    words = line.split()
    return (
        2 <= len(words) <= _ENTRY_RUN_WORDS and not re.search(r"\d{3}|[:@]", line)
        and (words[0][0].isupper() or words[0] in _NAME_PARTICLES)
    )


def _has_entry_run(lines: list[str]) -> bool:
    run = 0
    for line in lines:
        # Neither counted nor a break: names on both sides still make a run.
        if _INSTITUTION_RE.search(line):
            continue
        run = run + 1 if _is_short_entry_line(line) else 0
        if run >= _ENTRY_RUN_LINES:
            return True
    return False


def _flowing_words(line: str) -> int:
    """How much running text a line carries; none for a heading, a name or a title."""
    if _DOI_RE.search(line) or "://" in line or "@" in line or _is_titled_entry(line):
        return 0
    words = re.findall(r"[^\W\d_]+", line)
    if not any(word[0].islower() or word[0].isupper() for word in words):
        # A script without cases, or without spaces: go by the letters.
        letters = sum(map(len, words))
        return letters // 3 if letters >= 12 else 0
    return len(words) if len(words) >= 4 and sum(w.islower() for w in words) * 2 > len(words) else 0


def _text_start(lines: list[str]) -> int | None:
    """Where running text begins, counted over consecutive lines as columns wrap it."""
    start, total = 0, 0
    for index, line in enumerate(lines):
        weight = _flowing_words(line)
        if not weight:
            start, total = index + 1, 0
            continue
        total += weight
        if total >= _RUNNING_WORDS:
            return start
    return None


def _title_block(match: re.Match, head: str) -> tuple[list[str], list[str], bool]:
    """Lines above the title, those before the text, and whether any text follows."""
    lines = _filled_lines(head[match.end():].partition("\n")[2])
    text = _text_start(lines)
    body = next((i for i, line in enumerate(lines) if _BODY_START_RE.match(line)), len(lines))
    end = min(_TITLE_BLOCK_LINES, body, len(lines) if text is None else text)
    return _filled_lines(head[:head.rfind("\n", 0, match.start()) + 1]), lines[:end], text is not None


def _is_names(line: str) -> bool:
    """Whether a line holds nothing but full personal names."""
    # Digits are affiliation marks, not the date of "Epub 2013 Dec 12".
    if re.search(r"[:@]|\bet al\b|\d{3}", line):
        return False
    names = [
        name.split() for name in re.split(r"[,;&\u00b7]|\band\b", re.sub(r"[\d*\u2020\u2021()\[\]]", " ", line))
        if name.strip()
    ]
    return bool(names) and all(
        2 <= len(name) <= 4 and all(
            word in _NAME_PARTICLES or re.fullmatch(r"[^\W\d_][\w.'\u2019-]*", word) and word[0].isupper()
            # "NIPS Workshop" is no name; a line all in capitals may be.
            and (line.isupper() or len(word.rstrip(".")) == 1 or not word.rstrip(".").isupper())
            for word in name
        )
        for name in names
    )


def _is_one_entry(above: list[str], below: list[str], surname: str | None, title: str) -> bool:
    """Whether other entries stand around the title, as on a contents page or a list.

    A false yes only leaves a copy capped, so doubt counts as yes.
    """
    if (
        any(map(_ISBN_RE.match, above + below)) or any(map(_is_titled_entry, above + below[1:]))
        or _has_entry_run(below[1:])
    ):
        return True
    # The first line below the title is the document's own byline.
    for lines, first in ((above, 0), (below, 1)):
        for index in range(first, len(lines)):
            line = lines[index]
            # A cover sheet repeats the title over its authors.
            if not _is_names(line) or _title_occurrences(title, " ".join(lines[max(0, index - 2):index])):
                continue
            previous = lines[index - 1] if index else ""
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if (
                _names_author(surname, line)
                # Above the title, another author and a page number end an entry.
                or (not first and _PAGES_RE.fullmatch(following))
                or (
                    len(re.findall(r"[^\W\d_]{2,}", previous)) >= 2
                    and not re.search(r"[:@]", previous) and not _is_names(previous)
                )
            ):
                return True
    return False


def _introduces_other(previous: str, prefix: str) -> bool:
    """Whether the words leading to a DOI say it is not the document's."""
    words = list(_OTHER_DOI_RE.finditer(prefix))
    # "Scientific Data 15 (2014), doi:" is the document's journal.
    if words and not re.search(r"\d", prefix[words[-1].end():]):
        return True
    return bool(
        not _DOI_LABEL_RE.sub("", prefix)
        and _OTHER_DOI_RE.search(previous) and re.search(r"(?::|\bat|\bfrom|\bin)\s*$", previous)
    )


def _is_cut_or_glued(doi: str, own: str) -> bool:
    """Whether *doi* is the cited one broken off by the layout, or with text glued on."""
    if own.startswith(doi):
        # The layout breaks a DOI at a separator, and a book's DOI ends before one.
        return doi == own or doi[-1] in "-._/" or own[len(doi)] in "-._/"
    return doi.startswith(own) and bool(_GLUED_RE.match(doi, len(own)))


def _own_dois(lines: list[str], cited: list[str], strong: bool, deposit: bool) -> set[str]:
    """Other DOIs the title block and running head give the document itself.

    Not those of its data, code or supplements, nor of a preprint, which is the same work,
    nor the beginning of the cited one (a book, or a DOI the layout cut). With *strong*,
    only a DOI of the cited registrant counts: repositories and versions have their own.
    With *deposit* (year and abstract shown), a deposit registrant's does not either.
    """
    found = set()
    for previous, line in zip(["", *lines], lines):
        if _is_prose(line) or _NUMBERED_ENTRY_RE.search(line):
            continue
        for printed in _DOI_RE.finditer(line):
            doi = _normalise_doi(printed.group(0).rstrip(".)]"))
            if not (
                _introduces_other(previous, line[:printed.start()])
                or any(doi.startswith((own + ".", own + "/")) for own in cited)
                or any(_is_cut_or_glued(doi, own) for own in cited)
                or strong and (
                    doi.split("/")[0] not in {own.split("/")[0] for own in cited}
                    or deposit and doi.split("/")[0] in _DEPOSIT_PREFIXES
                )
                or any(pattern.match(doi) for pattern in _sources._preprint_doi_patterns())
            ):
                found.add(doi)
    return found


def _has_a_paper_s_body(text: str) -> bool:
    """Whether the document is as long as a whole paper."""
    # A character of an unspaced script carries what about three letters do.
    length = len(re.sub(r"\s+", " ", text)) + 2 * len(_UNSPACED_RE.findall(text))
    return length >= _BODY_CHARS


def web_located_identity(
    ref: dict, resolve_result: dict | None, text: str, file_format: str | None,
    full_text: str | None = None,
) -> tuple[str, str]:
    """Return ``(decision, note)``: ``admitted``, ``capped`` or ``rejected``.

    *text* may be only the first pages; *full_text* is then the whole document.

    Called after the ordinary identity gate accepted the document. ``admitted``
    needs, in a PDF, the citation's own title and first author in the document's
    front matter and its DOI or year in the opening part, and no other DOI of its
    own: for a copy showing its abstract or the cited DOI line, one of the same
    registrant. A copy with no abstract and no line holding the cited DOI must also show
    all this before any list of references, carry text of its own, and not print
    the title as one entry among others. A web page can carry all of it while
    only describing the work. A plain list of works naming it is rejected.
    """
    probe = _sources.document_identity_probe(ref, text, None, None)
    head = unicodedata.normalize("NFKC", text or "")[:DOCUMENT_IDENTITY_HEAD_CHARS]
    title = str(ref.get("title") or (resolve_result or {}).get("title") or "")
    surname = _first_author_surname(ref)
    role = _title_role(title, surname, head, str(ref.get("raw_entry") or ""))
    if role == "listed":
        return "rejected", "the document lists the cited work; it is not the cited work"
    confirmed = (
        role == "own" and probe.get("ok") and probe.get("decision") == "confirmed"
        and probe.get("expected_title_source") in _CITATION_TITLES
    )
    dois = [_normalise_doi(ref.get("doi"))]
    if (resolve_result or {}).get("status") == "resolved" and not _resolve_has_hard_identity_conflict(resolve_result):
        dois.append(_normalise_doi((resolve_result or {}).get("doi")))
    dois = [doi for doi in dois if doi]
    year = re.match(r"\d{4}", str(ref.get("year") or ""))

    def prints_doi(*texts: str) -> bool:
        return any(_contains_doi(_norm(part), doi) for part in texts for doi in dois)

    def dated(part: str) -> bool:
        return bool(year) and year.group(0) in _own_years(title, surname, part)

    # A paper showing its abstract, or the cited DOI on a line of its own.
    self_evident = bool(
        confirmed and probe.get("author_ok") is True and (prints_doi(head) or dated(head))
        and (_ABSTRACT_RE.search(head) or _prints_its_doi(head, dois))
    )
    # What the document says of itself stands before the works it cites.
    opening = head[:_references_start(head, title)]
    joined = _DOI_WRAP_RE.sub(r"\1", opening)
    if not self_evident:
        missing = []
        if not (confirmed and _title_occurrences(title, opening)):
            missing.append("title")
        if probe.get("author_ok") is not True:
            missing.append("first author")
        if not (prints_doi(opening, joined) or dated(opening)):
            missing.append("DOI or year")
        if missing:
            return "capped", (
                "found by web search; the document's first pages do not confirm the cited "
                + ", ".join(missing) + ", so the text is used with reduced reliability"
            )
    if file_format != "pdf":
        return "capped", (
            "found by web search on a web page; its title, first author and DOI or year match "
            "the citation, but a page can describe a work without being it, so the text is "
            "used with reduced reliability"
        )
    front = _DOI_WRAP_RE.sub(r"\1", head)
    above, below, has_text = _title_block(_title_occurrences(title, front)[0], front)
    if not self_evident and (not has_text or _is_one_entry(above, below, surname, title)):
        return "capped", (
            "found by web search; the cited title may stand as one entry of a list or catalogue, "
            "or no text of its own follows it, so the text is used with reduced reliability"
        )
    if dois and not prints_doi(opening, joined) and _own_dois(
        above + below, dois, self_evident,
        self_evident and dated(head) and bool(_ABSTRACT_RE.search(head)),
    ):
        return "capped", (
            "found by web search; its title, first author and year match the citation, but it "
            "prints another DOI as its own, so it may be another work and the text is used "
            "with reduced reliability"
        )
    if not _has_a_paper_s_body(unicodedata.normalize("NFKC", full_text or text or "")):
        return "capped", (
            "found by web search; its title, first author and DOI or year match the citation, "
            "but it is too short to tell the work from a summary or a review of it, so the "
            "text is used with reduced reliability"
        )
    return "admitted", (
        "found by web search; the document's own first pages confirm the cited title, "
        "first author and DOI or year"
    )
