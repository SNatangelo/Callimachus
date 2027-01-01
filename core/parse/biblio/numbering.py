#!/usr/bin/env python3
# core/parse/biblio/numbering.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Numbered and opaque-keyed bibliography entry markers, entry numbers and keyed-spine detection."""

import re
import unicodedata

try:
    import core.parse.parser_text as parser_text
except ImportError:  # direct execution fallback
    import parser_text

from .lines import _AY_NAME_PARTICLES, _looks_authoryear_ref_start


# A numbered reference-entry start, across publisher styles:
#   "[12] " | "[12]. " | "12. " | "12) "  (IEEE / Vancouver / AMA / NLM),
#   "(12) "                     (ACS),
#   "12W."                      (AIP/APS: the number is glued to the first
#                                author's initial, with no separator).
# Each alternative carries its own trailing so the entry text starts cleanly.
# A physical newline is a separator only when it opens the entry itself. PDF
# extraction can put a terminal page number ("454.", "2024.") on a line of
# its own just before the next marker; accepting every ``\s+`` there consumes
# that next marker and silently loses the reference.
_NUM_SEPARATOR = r"(?:[^\S\r\n]+|[^\S\r\n]*\r?\n(?=[^\S\r\n]*[\"“‘']?[^\W\d_]))"
_NUM_MARKER = (
    rf"(?:\[(\d+)\](?:\.)?(?:{_NUM_SEPARATOR}|(?=[\"“‘']?[^\W\d_]))"
    rf"|\((\d+)\){_NUM_SEPARATOR}"
    rf"|(\d+)[.)]{_NUM_SEPARATOR}"
    r"|(\d+)(?=[A-Z]\.))"
)
_REF_ENTRY_NUM_RE = re.compile(r"^\s*" + _NUM_MARKER)
# A bare number that opens a line right after a word broken at a hyphen
# continues that word ("SARS-CoV-" / "2. N Engl J Med", "COVID-" / "19. Lancet",
# "446-" / "454."): read as a label it duplicated a real one and the manuscript
# was refused, or it opened a phantom entry that swallowed the next real one.
# A bracketed "[2]" or "(2)" is never a wrapped number.
_NOT_AFTER_HYPHEN_WRAP = r"(?<![^\W_][-\u2010\u2011\u2013]\n)(?<![^\W_][-\u2010\u2011\u2013]\r\n)"
_HYPHEN_WRAP_END_RE = re.compile(r"[^\W_][-\u2010\u2011\u2013]\r?\n\Z")

# A number-led line whose next word cannot open a reference entry is a wrapped
# day of month, page or year, not an entry label: "Epub 2020 Dec" / "10. PMID:
# 30000000." or "914-" / "23. Epub 2020 Jun 12.".
_CONTINUATION_OPENER_RE = re.compile(
    r"[^\S\r\n]*(?:PMID|PMCID|doi|Epub|Available|Accessed|Erratum|Published"
    r"|Retrieved|Updated|Cited)\b[^\S\r\n]*[:.]?",
    re.IGNORECASE,
)


def _continues_wrapped_number(following: str) -> bool:
    """True when the text after a number-led line start opens with a word that
    never starts a reference entry (see _CONTINUATION_OPENER_RE)."""
    return bool(_CONTINUATION_OPENER_RE.match(following))


MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
          r"|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE_FOLLOWS_RE = re.compile(rf"[^\S\r\n]*{MONTH}\.?[^\S\r\n]+(?:1[5-9]|20)\d\d\b", re.IGNORECASE)
_ACCESS_CONTEXT_END_RE = re.compile(
    rf"(?:\b(?:accessed|cited|retrieved|updated)(?:[^\S\r\n]+(?:on|at))?[^\S\r\n]*[:.]?"
    rf"|\b{MONTH}\.?(?:[^\S\r\n]+\d{{1,2}})?)[^\S\r\n]*\Z", re.IGNORECASE)


def _is_wrapped_access_date(text: str, match) -> bool:
    """A line-start "9 March 2024)." right after "Accessed" / "(accessed" / "cited"
    / "Retrieved" / "Updated" (or a month) is the wrapped date of that line, not
    the label of an entry.  A real entry opening with a name such as "9 Martin J"
    has no year after the month, so it is untouched."""
    if not _DATE_FOLLOWS_RE.match(text[match.end():]):
        return False
    at = _label_start(text, match)
    line_start = text.rfind("\n", 0, at) + 1
    previous = text[text.rfind("\n", 0, max(line_start - 1, 0)) + 1:max(line_start - 1, 0)]
    return line_start > 0 and bool(_ACCESS_CONTEXT_END_RE.search(previous.rstrip("([ \t")))


_DOI_LABEL_END_RE = re.compile(r"(?:\bdoi[^\S\n]*:?|\bdoi\.org/)\s*\Z", re.IGNORECASE)
_DOI_REST_RE = re.compile(r"\s*\d{4,9}/\S+[^\S\n]*(\S?)")


def _is_wrapped_doi(text: str, match, before: int | None, after: int | None) -> bool:
    """A line-start "10. 1999/55512" below a line that ends with "doi:" or "https://doi.org/"
    is the rest of that DOI, not entry 10.

    Between entries 9 and 11, and below entry 9 when words follow it ("10. 2019/20 Annual
    survey"), it is entry 10."""
    at = _label_start(text, match)
    rest = _DOI_REST_RE.match(text, at + 3) if text.startswith("10.", at) else None
    return bool(rest and _DOI_LABEL_END_RE.search(text[max(0, at - 40):at])
                and not (before == 9 and (after == 11 or after is None and rest[1])))


def _label_start(text: str, match) -> int:
    """Offset of the label itself, past the indentation the marker allows."""
    return match.start() + len(match.group(0)) - len(match.group(0).lstrip())


def _hyphen_run_is_labels(text: str, run: list, before: int | None,
                          after: int | None, number_of) -> bool:
    """Whether a run of bare numbers after hyphen-ended lines are entry labels.

    The run must continue the kept sequence exactly (before + 1, + 2, ...), no
    number may open with a word that never starts an entry, and either the next
    kept label resumes right after the run, or the run closes the list and every
    number opens like an entry (a capital): a visible phantom entry is
    preferable to an entry silently swallowing the next one and its DOI."""
    if before is None:
        return False
    numbers = [number_of(m) for m in run]
    if numbers != list(range(before + 1, before + 1 + len(run))):
        return False
    if any(_continues_wrapped_number(text[m.end():]) for m in run):
        return False
    if after is not None:
        return after == numbers[-1] + 1
    return all(re.match(r"[^\S\n]*[^\W\d_]", text[m.end():])
               and re.match(r"[^\S\n]*(.)", text[m.end():]).group(1).isupper()
               for m in run)


def _drop_hyphen_wrapped_labels(text: str, matches: list, number_of) -> list:
    """*matches* without the bare numbers that continue a hyphen-broken word.

    A run of such numbers the kept labels skip exactly (kept n-1 before it,
    n+k+1 after it) is the labels of entries n..n+k after entries ending in "-"
    ("17-" / "2. Herbst"): they stay, or the entries would merge under one
    number.  So does a run that closes the list, continues the kept sequence
    and opens like entries (a capital), after any hyphen or dash, but not a
    wrapped "914-" / "23. Epub 2020 Jun 12. doi:..."."""
    def wrapped(match) -> bool:
        at = _label_start(text, match)
        line_start = text.rfind("\n", 0, at) + 1
        return text[at:at + 1].isdigit() and bool(_HYPHEN_WRAP_END_RE.search(
            text[max(0, line_start - 4):line_start]))

    matches = [m for m in matches if not _is_wrapped_access_date(text, m)]
    kept, before = [], None
    for match, after in zip(matches, [*map(number_of, matches[1:]), None]):
        if not _is_wrapped_doi(text, match, before, after):
            kept.append(match)
            # A year or another number that opens a line inside entry 9 does not end it.
            before = number_of(match) if number_of(match) in (9, 10) else before
    matches = kept
    flags = [wrapped(match) for match in matches]
    result = []
    index = 0
    while index < len(matches):
        if not flags[index]:
            result.append(matches[index])
            index += 1
            continue
        end = index
        while end < len(matches) and flags[end]:
            end += 1
        run = matches[index:end]
        before = next((number_of(matches[i]) for i in range(index - 1, -1, -1)
                       if not flags[i]), None)
        after = number_of(matches[end]) if end < len(matches) else None
        if _hyphen_run_is_labels(text, run, before, after, number_of):
            result.extend(run)
        index = end
    return result


def _entry_num(m) -> int:
    """The reference number from a numbered-entry match, whichever alternative
    (bracket / paren / dot / glued-initial) captured it."""
    for g in m.groups():
        if g is not None:
            return int(g)
    return 0


# Nature puts the entry number on a line of its own, with the entry below it:
#   "1."
#   "Murray, C. J. et al. Global burden of bacterial antimicrobial resistance…"
# The trailing period is required: a bare "12" on its own line is a page number.
_LONE_NUM_RE = re.compile(r"^\s*(\d{1,3})[.)]\s*$")

# Labels the strict marker above does not take, because on their own they are
# too easy to confuse with a wrapped locator: "1 Siegel", "1<tab>Siegel",
# "1.Siegel", "1: Siegel", "1 - Siegel", or "1" alone on its line above
# "Siegel" (LibreOffice's PDF of a BMJ list).  A bare space, tab or line break
# must be followed by a capital, an opening quote or a name particle plus a
# capital; an explicit separator may be followed by any letter.  Read as
# unnumbered, such a list fell to the author-year splitter, which cut every entry
# before its journal and gave entry n the authors and title of entry n+1.  See
# _loose_numbered_matches.
_LOOSE_NUM_MARKER_RE = re.compile(
    r"(?m)" + _NOT_AFTER_HYPHEN_WRAP + r"^[^\S\r\n]*(\d{1,3})"
    r"(?:[.):][^\S\r\n]*(?=[\"“‘']?[^\W\d_])"
    r"|[^\S\r\n]+[-–—][^\S\r\n]+(?=[\"“‘']?[^\W\d_])"
    r"|(?P<bare>(?:[^\S\r\n]+|[^\S\r\n]*\r?\n[^\S\r\n]*)(?=\S)))"
)
_BARE_QUOTED_START_RE = re.compile(r"[\"“‘'][^\W\d_]")
_BARE_PARTICLE_START_RE = re.compile(_AY_NAME_PARTICLES + r"(\S)")


def _bare_entry_start(text: str, match) -> bool:
    """Whether the text after a bare number (space, tab or line break) opens
    an entry the strict reading takes: an opening quote plus a letter, any
    Unicode capital (Š, Ł, Č, Ž, Ő as well as A-Z), or a name particle plus a
    capital."""
    following = text[match.end():]
    if _BARE_QUOTED_START_RE.match(following):
        return True
    if following[:1].isupper():
        return True
    particle = _BARE_PARTICLE_START_RE.match(following)
    return bool(particle and particle.group(1).isupper())


# "¹ Smith J, ...", or as .txt and .md may type it: "^1^ Smith J, ...", "<sup>1</sup> Smith J, ...".
# Word's raised digits arrive as "⟦SUP:1⟧".
_RAISED_LABEL_RE = re.compile(
    r"(?m)^[^\S\r\n]*(?:(?:\^|<sup>|⟦SUP:)(\d{1,3})(?:\^|</sup>|⟧)|([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}))"
    r"[^\S\r\n]*(?=[\"“‘']?[^\W\d_])")
_PLAIN_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_ONE_LETTER_RE = re.compile(r"[^\W\d_](?![^\W_])")  # "²H-labelled", but also "²J. Smith"
_ISOTOPE_RE = re.compile(r"[^\W\d_](?:-|[^\S\r\n]+(?=[^\W\d_])[^A-Z])")  # "¹⁸F-FDG", "¹⁸F uptake"


# "[1]:", "[1].", "[1]Smith", "1.)", "Ref. 1.", "①", "［1］", "[R1]", "{1}" and "#1" label an entry
# too.  The readers that do not know one cut the list before each journal: entry n took the
# authors and title of entry n+1.  Each named group is one kind of label.
_WRITTEN_LABEL_RE = re.compile(
    r"(?m)^(?P<indent>[^\S\r\n]*)(?:"
    r"\[(?P<square>\d{1,3})\](?:[:.][^\S\r\n]*|(?=[\"“‘']?[^\W\d_]))"
    r"|(?P<paren>\d{1,3})\.\)[^\S\r\n]*"
    r"|(?i:ref)\.?[^\S\r\n]*(?P<ref>\d{1,3})\.[^\S\r\n]*"
    r"|(?P<circled>[①-⑳㉑-㉟㊱-㊿])[^\S\r\n]*"
    r"|［(?P<wide>\d{1,3})］[:.]?[^\S\r\n]*"
    r"|\[R(?P<lettered>\d{1,3})\][:.]?[^\S\r\n]*"
    r"|\{(?P<braced>\d{1,3})\}[:.]?[^\S\r\n]*"
    r"|#(?P<hashed>\d{1,3})[:.]?[^\S\r\n]+)"
    # A word, or what may also be the rest of a wrapped line: a digit or an emphasis mark.
    r"(?=[\"“‘']?(?:(?P<word>[^\W\d_])|[\d*_]))")


def with_plain_written_labels(text: str) -> str:
    """*text* with those labels typed "[1] ", when they open the list with 1 and go on with 2
    in the same kind of label; "[1]:", "1.)" and "Ref. 1." may alternate in one list.

    An entry that opens with a digit or an emphasis mark ("3D printing", "*Smith") is one only
    after a space and with the number that comes next: "[12]: 45-50" is a wrapped line."""
    def kind(match) -> str:
        return next(name for name, value in match.groupdict().items()
                    if value and name not in ("indent", "word"))

    def number(match) -> int:
        value = match[kind(match)]
        return int(value) if value.isdecimal() else int(unicodedata.numeric(value))

    def family(match) -> str:
        return "typed" if kind(match) in ("square", "paren", "ref") else kind(match)

    found = list(_WRITTEN_LABEL_RE.finditer(text))
    if not found or text[:found[0].start()].strip() or number(found[0]) != 1:
        return text
    found = [match for match in found if family(match) == family(found[0])]
    labels, previous = {}, 0
    for match, following in zip(found, [*found[1:], None]):
        if match["word"] or (match[0][-1].isspace() and number(match) == previous + 1
                             and not (following and number(following) == number(match))):
            previous = number(match)
            labels[match.start()] = previous
    if found[0].start() not in labels or 2 not in list(labels.values())[1:]:
        return text
    return _WRITTEN_LABEL_RE.sub(
        lambda match: f"{match['indent']}[{labels[match.start()]}] "
        if match.start() in labels else match[0], text)


def with_plain_raised_labels(text: str) -> str:
    """*text* with its raised labels typed "1 Smith J, ...", when they open the list as 1, 2, 3, ...

    A raised number out of sequence between them ("¹⁸F uptake" on a wrapped line) stays as it
    is, and so do raised notes that start again from 1 below the list.  One that opens a whole
    entry (a number typed twice) becomes plain too: the reader of plain labels refuses it."""
    def number(match) -> int:
        return int((match.group(1) or match.group(2)).translate(_PLAIN_DIGITS))

    text = with_plain_written_labels(text)
    found = list(_RAISED_LABEL_RE.finditer(text))
    labels = []
    for match, following in zip(found, [*found[1:], None]):
        if number(match) == len(labels) + 1 and not (
                following and number(following) == number(match)
                and _ONE_LETTER_RE.match(text, match.end())):
            labels.append(match)
    if len(labels) < 3 or labels[0] is not found[0] or not _opens_the_list(text[:labels[0].start()]):
        return text
    last = found.index(labels[-1])
    below = found[last + 1:]
    ends = [match.start() for match in found[1:last + 1]]
    whole = [_YEAR_RE.search(text, match.end(), end) for match, end in zip(found, ends)]
    labels = [match for index, match in enumerate(found[:last + 1]) if match in labels or (
        whole[index - 1] and whole[index] and number(match) <= len(labels)
        and not _ISOTOPE_RE.match(text, match.end()))]
    # A second list of sources, or a gap, is for the reader of plain labels to refuse.
    if below and (number(below[0]) != 1 or _YEAR_RE.search(text[below[0].end():])):
        labels += below
    parts, end = [], 0
    for match in labels:
        parts += [text[end:match.start()], f"{number(match)} "]
        end = match.end()
    return "".join(parts) + text[end:]


# "The works cited are listed in order of appearance.", "Le opere citate:": one sentence.  An
# entry without a number may stand there too, and must not be taken for the introduction.
_INTRODUCTION_RE = re.compile(
    r"(?is)(?=\D{1,200}\Z)[^.:]*"
    r"(?::|\b(?:references|sources|works|articles|cited|listed)\b[^.:]*\.)\Z")


def _opens_the_list(above: str, *, alone: bool = True) -> bool:
    """Whether a label with *above* before it is the first of its list: there is nothing, one
    short line (a heading the cut left behind) or, for labels *alone* there, a sentence that
    introduces the list."""
    lines = [line.strip() for line in above.splitlines() if line.strip()]
    return (not lines or (len(lines) == 1 and len(lines[0]) <= 40)
            or (alone and _INTRODUCTION_RE.match(" ".join(lines)) is not None))


def opens_with_bare_one(text: str) -> bool:
    """Whether the first entry is labelled "1 Smith J, ..."."""
    first = _LOOSE_NUM_MARKER_RE.search(text)
    return bool(first and int(first.group(1)) == 1 and _opens_the_list(text[:first.start(1)])
                and (first.group("bare") is None or _bare_entry_start(text, first)))


def _loose_spine_trusted(text: str, loose: list, strict: list) -> bool:
    """A loose run replaces the strict labels only when it keeps every line
    they open, and only when it opens the list.  Numbered figure legends or
    table notes after a real list must not take the list's place."""
    lines = {text.count("\n", 0, m.start(1)) for m in loose}
    if any(text.count("\n", 0, _label_start(text, m)) not in lines for m in strict):
        return False
    return _opens_the_list(text[:loose[0].start(1)], alone=not strict)


def list_above_other_labels(text: str, strict: list) -> str | None:
    """The first entry of a list typed "1 Smith J, ..." that ends above the *strict* labels.

    They start again from 1, as the steps "1. Wash it." below the list do: read alone, they
    took the place of the references with their numbers.  Notes above the references ("1 Data
    available at https://...") print no year."""
    if not strict or _entry_num(strict[0]) != 1:
        return None
    above = text[:_label_start(text, strict[0])]
    loose = _loose_numbered_matches(above, strict_reading_ok=True)
    if loose is None or not _loose_spine_trusted(above, loose, []):
        return None
    ends = [match.start() for match in loose[1:]] + [len(above)]
    entries = [above[match.end():end] for match, end in zip(loose, ends)]
    return entries[0] if all(
        _YEAR_RE.search(entry) and _reads_as_whole_entry(entry) for entry in entries) else None


_YEAR_RE = re.compile(r"\b(?:1[5-9]|20)\d{2}\b")


def _alone_on_its_line(text: str, match) -> bool:
    return "\n" in text[match.end(1):match.end()]


def _a_label_holds_two_entries(text: str, matches: list) -> bool:
    """True when the text under a lone-number label opens a second entry
    author-year style: the numbers are then page numbers above an unnumbered
    list, and reading them as labels would merge entries in pairs.  A line
    counts only after a finished entry: the lines above it hold a year and do
    not end in an open author list ("Hui R," / "Yokoi T, ...")."""
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        lines = [line.strip() for line in text[match.end():end].splitlines() if line.strip()]
        for j in range(1, len(lines)):
            if (not re.search(r"(?:,|&|\band)$", lines[j - 1])
                    and _YEAR_RE.search(" ".join(lines[:j]))
                    and _looks_authoryear_ref_start(
                        lines[j], lines[j + 1] if j + 1 < len(lines) else "")):
                return True
    return False


def _exact_label_series(text: str, strict: list, wide: list) -> list | None:
    """*strict* labels completed to exactly 1, 2, ..., N in source order, or None.

    A bare label whose entry opens unusually ("100,000 Genomes", "d'Addario",
    "eBioMedicine") is not in *strict*; it is re-admitted only at a gap and
    only as the exact missing number, so a wrapped "227 Part 1" or "3 FLAURA
    trial" inside another entry (a wrong number for that gap) is never taken.
    Two candidates for the same missing number make the series ambiguous."""
    strict_ids = {id(m) for m in strict}
    extras = [m for m in wide if id(m) not in strict_ids]
    series: list = []
    expected = 1
    lower = -1
    for label in strict:
        number = int(label.group(1))
        if number < expected:
            return None
        while expected < number:
            candidates = [m for m in extras if lower < m.start() < label.start()
                          and int(m.group(1)) == expected]
            if len(candidates) != 1:
                return None
            series.append(candidates[0])
            lower = candidates[0].start()
            expected += 1
        series.append(label)
        lower = label.start()
        expected += 1
    return series


def _reads_as_whole_entry(chunk: str) -> bool:
    """A chunk long enough to be a source: a DOI or URL, or a year and at least
    two sentence breaks.  A wrapped "March 2024)." or a page number is not."""
    chunk = " ".join(chunk.split())
    if re.search(r"\b10\.\d{4,9}/\S+|https?://\S+", chunk):
        return len(chunk) >= 40
    return len(chunk) >= 40 and bool(_YEAR_RE.search(chunk)) and chunk.count(". ") >= 2


def _with_tail_label(text: str, series: list, wide: list) -> list:
    """*series* plus the entry after its last label, when that entry opens
    unusually ("100,000 Genomes" last in the list): a bare line-start label
    numbered exactly last + 1 whose chunk reads as a whole entry.  A wrapped
    "12 March 2024)." or a page number does not qualify; two qualifying labels
    are ambiguous."""
    expected = int(series[-1].group(1)) + 1
    tail = [m for m in wide if m.start() > series[-1].start() and m not in series
            and int(m.group(1)) == expected and _reads_as_whole_entry(text[m.end():])]
    if len(tail) > 1:
        raise ValueError(
            "numbered bibliography labels cannot be split unambiguously: "
            f"label {expected} opens more than one line after the last entry")
    return series + tail


def _loose_series_evidence(matches: list) -> bool:
    """Whether most of 1..N are present among *matches*: the numbers are the
    list's own numbering even though no exact series can be formed from them."""
    numbers = sorted({int(m.group(1)) for m in matches})
    if 1 not in numbers:
        return False
    best = 0
    for count, number in enumerate(numbers, 1):
        if count >= 0.8 * number:
            best = number
    return best >= 5


def _loose_numbered_matches(text: str, strict_reading_ok: bool = False) -> list | None:
    """Line-opening loose labels, only when they ARE the list's numbering:
    at least three, and exactly 1, 2, ..., N in source order.  Any other run
    (a wrapped "12 Suppl", a gap, a repeat) returns None and leaves the list to
    the paths that read it before.

    Raises ValueError when most of 1..N are present as labels yet no exact
    series can be formed and the strict reading (*strict_reading_ok*) does not
    take the list either: falling back to the author-year cut would shift
    every entry without a warning."""
    wide = [m for m in _LOOSE_NUM_MARKER_RE.finditer(text)
            if not _continues_wrapped_number(text[m.end():])
            and not _is_wrapped_access_date(text, m)]
    candidates = [m for m in wide if not m.group("bare") or _bare_entry_start(text, m)]
    alone = [_alone_on_its_line(text, m) for m in candidates]
    matches = candidates
    if any(alone) and not all(alone):
        # Among "1 Siegel" labels a number alone on its line is a page number
        # or a wrapped volume ("2018;" / "553" / "Suppl 2:446"), not a label,
        # unless the two kinds together make up the series: pdfminer renders
        # one tab-separated list with "1" above "Siegel" and "12 Aberle" inline.
        union = _exact_label_series(text, candidates, [])
        if union is not None and len(union) >= 3:
            return union
        matches = [m for m, a in zip(candidates, alone) if not a]
        wide = [m for m in wide if not _alone_on_its_line(text, m)]
    elif matches and all(alone) and _a_label_holds_two_entries(text, matches):
        return None
    series = _exact_label_series(text, matches, wide) if matches else None
    if series is not None and len(series) >= 3:
        return _with_tail_label(text, series, wide)
    if (not strict_reading_ok and len(matches) >= 5
            and _loose_series_evidence(matches)):
        raise ValueError(
            "numbered bibliography labels cannot be split unambiguously: "
            f"{len(matches)} line-opening labels do not form one exact 1..N series "
            f"(first {text[matches[0].start():].strip().splitlines()[0][:60]!r})")
    return None


def _entry_start_num(line: str) -> int | None:
    """The number opening a reference entry, whether it sits with the entry text
    ("[12] Author…", "12. Author…") or alone on its line (Nature).  None when the
    line does not open an entry.

    Only the boundary detectors use this: knowing *where the numbering runs* is
    what tells the reference list apart from whatever the PDF interleaves with
    it.  Splitting the entries themselves is a different job, done elsewhere."""
    m = _REF_ENTRY_NUM_RE.match(line)
    if m:
        return _entry_num(m)
    m = _LONE_NUM_RE.match(line)
    return int(m.group(1)) if m else None


def _opaque_numeric_entry_has_substantive_body(
    lines: list[str], index: int,
) -> bool:
    """Whether a numbered marker in a keyed bibliography has entry text.

    PDF extraction can leave trailing whitespace after a year-only continuation
    line, which makes the generic marker regex look as if it has a separator and
    an entry body. A real inline marker has non-whitespace text after its match;
    a detached short marker can take its body from the next nonblank line.
    """
    line = lines[index]
    if _entry_start_num(line) is None:
        return False
    match = _REF_ENTRY_NUM_RE.match(line)
    if match and line[match.end():].strip():
        return True
    if not _LONE_NUM_RE.fullmatch(line):
        return False
    body_index = index + 1
    while body_index < len(lines) and not lines[body_index].strip():
        body_index += 1
    if body_index >= len(lines):
        return False
    body_line = lines[body_index].strip()
    lowered = body_line.lower()
    return bool(
        body_line
        and _entry_start_num(body_line) is None
        and not parser_text._APPENDIX_PREFIX_RE.match(lowered)
        and not _OPAQUE_PAGE_FOOTER_RE.fullmatch(lowered)
        and not _OPAQUE_PAGE_NUMBER_RE.fullmatch(lowered)
    )


_OPAQUE_KEY_ENTRY_RE = re.compile(
    r"(?m)^[ \t]*(?P<prefix>(?P<label>\[[^\]\r\n]+\])"
    r"(?:[ \t]+(?=\S)|[ \t]*(?:\r?\n[ \t]*)+(?!\[)(?=\S)))"
)
_OPAQUE_KEY_LABEL_ONLY_RE = re.compile(
    r"^[ \t]*(?P<label>\[[^\]\r\n]+\])[ \t]*$"
)
# NLM/Vancouver web and medium designators wrap onto a line of their own inside
# an ordinary numbered entry: "[Internet] Geneva: WHO; 2020.", "[cited 2021 Jan
# 5] Available from: ...".  They are part of the entry, not a key: counted as
# keys, two of them made the list a malformed keyed spine and the whole
# bibliography was dropped.
_NLM_DESIGNATOR_LINE_RE = re.compile(
    r"^[ \t]*\[(?:internet|online|cd-rom|dvd|dissertation|thesis|preprint"
    r"|letter|editorial|abstract|(?:cited|updated|accessed|revised|modified)\b[^\]\r\n]*"
    r"|[^\]\r\n]*\bon the internet|in [a-z]+)\]",
    re.IGNORECASE,
)
_OPAQUE_PAGE_FOOTER_RE = re.compile(
    r"^appendix\s+[a-z0-9][a-z0-9._-]*\s+page\s+\d+\s*$",
    re.IGNORECASE,
)
_OPAQUE_APPENDIX_LABEL_RE = re.compile(
    r"^appendix\s+[a-z0-9][a-z0-9._-]*\s*$",
    re.IGNORECASE,
)
_OPAQUE_PAGE_NUMBER_RE = re.compile(r"^page\s+\d+\s*$", re.IGNORECASE)


def _opaque_key_entry_match_at(lines: list[str], index: int):
    """Match an inline or detached keyed entry start at one line index."""
    match = _OPAQUE_KEY_ENTRY_RE.match(lines[index])
    if match or not _OPAQUE_KEY_LABEL_ONLY_RE.fullmatch(lines[index]):
        return match
    body_index = index + 1
    while body_index < len(lines) and not lines[body_index].strip():
        body_index += 1
    if body_index >= len(lines):
        return None
    probe = "\n".join(lines[index:body_index + 1])
    return _OPAQUE_KEY_ENTRY_RE.match(probe)


def _opaque_keyed_spine_status(text: str) -> str | None:
    """Classify a repeated bracketed, nonnumeric bibliography-key spine.

    A valid spine can be parsed without inventing printed numbers.  A repeated
    spine that mixes numeric labels, duplicates keys, or contains a malformed
    bracket-start line is still recognized, but must fail closed rather than
    fall through to the ordinary line-numbered reference parser.
    """
    lines = (text or "").splitlines()
    page_furniture = set()
    for index in range(len(lines)):
        end = _opaque_page_furniture_end(lines, index)
        if end is not None:
            page_furniture.update(range(index, end))
    labels = []
    malformed_key_start = False
    numeric_entry_start = False
    orphan_key_start = False
    for index, line in enumerate(lines):
        if index in page_furniture:
            continue
        stripped = line.strip().lower()
        if (
            parser_text._APPENDIX_PREFIX_RE.match(stripped)
            and not _OPAQUE_PAGE_FOOTER_RE.fullmatch(stripped)
        ):
            break
        if _OPAQUE_PAGE_FOOTER_RE.fullmatch(stripped):
            continue
        if _NLM_DESIGNATOR_LINE_RE.match(line):
            continue
        match = _opaque_key_entry_match_at(lines, index)
        if match:
            label = match.group("label")[1:-1].strip()
            if label and not re.fullmatch(r"\d+", label):
                labels.append(" ".join(label.casefold().split()))
            else:
                numeric_entry_start = True
            if "\n" in match.group("prefix"):
                body_index = index + match.group("prefix").count("\n")
                if body_index < len(lines):
                    body_line = lines[body_index].strip().lower()
                    if (
                        parser_text._APPENDIX_PREFIX_RE.match(body_line)
                        or _OPAQUE_PAGE_FOOTER_RE.fullmatch(body_line)
                        or _OPAQUE_PAGE_NUMBER_RE.fullmatch(body_line)
                    ):
                        orphan_key_start = True
            continue
        label_only = _OPAQUE_KEY_LABEL_ONLY_RE.fullmatch(line)
        if label_only:
            label = label_only.group("label")[1:-1].strip()
            if label and not re.fullmatch(r"\d+", label):
                labels.append(" ".join(label.casefold().split()))
            else:
                numeric_entry_start = True
            orphan_key_start = True
            continue
        if _opaque_numeric_entry_has_substantive_body(lines, index):
            numeric_entry_start = True
        elif line.lstrip().startswith("["):
            malformed_key_start = True

    if len(labels) < 2:
        return None
    if (
        len(set(labels)) != len(labels)
        or numeric_entry_start
        or malformed_key_start
        or orphan_key_start
    ):
        return "ambiguous"
    return "valid"


def _opaque_key_entry_resumes(lines: list[str], start: int) -> bool:
    for index, line in enumerate(lines[start:], start):
        stripped = line.strip().lower()
        if (
            parser_text._APPENDIX_PREFIX_RE.match(stripped)
            and not _OPAQUE_PAGE_FOOTER_RE.fullmatch(stripped)
        ):
            return False
        if _opaque_key_entry_match_at(lines, index):
            return True
    return False


def _opaque_page_furniture_end(lines: list[str], index: int) -> int | None:
    """Return the line after appendix page furniture interposed in a keyed list."""
    stripped = lines[index].strip().lower()
    if _OPAQUE_PAGE_FOOTER_RE.fullmatch(stripped):
        end = index + 1
    elif (
        _OPAQUE_APPENDIX_LABEL_RE.fullmatch(stripped)
        and index + 1 < len(lines)
        and _OPAQUE_PAGE_NUMBER_RE.fullmatch(lines[index + 1].strip())
    ):
        end = index + 2
    else:
        return None
    return end if _opaque_key_entry_resumes(lines, end) else None
