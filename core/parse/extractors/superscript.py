#!/usr/bin/env python3
# core/parse/extractors/superscript.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Superscripts a text format CAN carry, and how to read them.

Plain text is blind to a raised digit: the .txt of a paper that cites by superscript
arrives with its citations already destroyed.  Markdown is not.  It has three ways to
say "this digit is raised", and the real converters use them — pandoc writes a DOCX
superscript run as ``^1,2^``, HTML-to-Markdown tools keep the ``<sup>1,2</sup>``, and
the Unicode raised digits (``¹²³``) survive any encoding that can hold the rest of the
paper, .txt included.

All three are an explicit typographic act by an author, or by a converter that held the
information and chose to keep it.  That puts them in the same class as DOCX's
``w:vertAlign`` and a PDF's glyph flags: we are TOLD which digits are raised, we do not
infer it.  So "can this file carry a citation marker" is not a question about the
extension — it is a question about the file, and a .md (or a .txt) that writes its
markers as ``^1^`` has them.

What still needs guarding is therefore not *is this digit raised* — that is settled —
but *is this raised digit a citation*: the exponent (``10^-5^``) and the unit
(``cm^2^``) are raised too.  That is the same short list the PDF converter screens for,
and it is screened for here with the same list.
"""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse import power_or_citation, superscript_exponent
    from core.parse.parsing_common import RANGE_DASHES, NUMBER_RUN
    from core.parse.word_lists import any_of, word_list
except ImportError:  # standalone use, as the other extractors allow
    import power_or_citation
    import superscript_exponent
    from parsing_common import RANGE_DASHES, NUMBER_RUN
    from word_lists import any_of, word_list


# Raised digits that are NOT citations: the tail of a unit or a function.  Shared with
# the PDF text heuristic, which meets exactly the same false friends.
FORMULA_PREFIXES = frozenset(word_list("number_words", "functions_and_units"))
CONTEXT_WORDS = rf"(?:{any_of(word_list('number_words', 'labels_before_a_number'))})"

# Where a document cites in brackets or by author and year and raises nothing but these,
# they are powers ("mc²", "height²"): one document has one citation style.  After a digit
# ("HER2²") they are read as before; bracket documents have their own rule for those.
_POWERS = ("2", "3")
_MARKER_RE = re.compile(r"⟦SUP:([^⟧]*)⟧")

UNICODE_DIGITS = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
}

# Comma and every dash a typesetter joins two citation numbers with: the minus sign
# of "11−18" is one of them, and a dash missing here does not fail loudly — it cuts
# the range at its first number and loses the rest in silence.
_SEPARATORS = "," + RANGE_DASHES
_UNI = "".join(UNICODE_DIGITS)
_RAISED_DIGITS = _UNI  # by value: the digits are listed in order

# <sup>1,2</sup> — HTML, and so also every Markdown dialect.
_HTML_SUP_RE = re.compile(r"<sup>([^<>]{1,40}?)</sup>", re.I)
# ^1,2^ — Pandoc, which is what a DOCX superscript run becomes on the way to Markdown.
_PANDOC_SUP_RE = re.compile(r"\^([^\s^]{1,20}?)\^")
# ¹²³ — the raised digits themselves, which need no markup to survive.
_UNICODE_SUP_RE = re.compile(f"[{_UNI}][{_UNI}{_SEPARATORS}]*")

# A typed run, alone or continuing what an extractor already marked: Word superscript
# formatting and typed characters meet inside one citation ("¹" then a raised ",2").
_SENTINEL = rf"⟦SUP:[\d{_SEPARATORS}]*⟧"
_PIECE = rf"(?:{_SENTINEL}|[{_UNI}]+)"
# "⁻" joins a range only between two raised numbers ("¹⁻³").
_TYPED_RUN_RE = re.compile(rf"{_PIECE}(?:[⁻{_SEPARATORS}]*{_PIECE})*")
# "Ca²⁺", "SO₄²⁻": a raised sign with no number after it is a charge.
_CHARGE_RE = re.compile(rf"[⁺⁻](?![{_UNI}])")
# "χ²", "η²": these lone Greek letters squared are statistics.  "interferon γ²" is not.
_GREEK_VARIABLE_RE = re.compile(r"(?<![\w\-‐‑])[χηστωρλμΧ]$")
# The element after a mass number: "¹⁸F-FDG", "⁹⁹ᵐTc".  "¹Next" and "¹showed" are not.
_NUCLIDE_RE = re.compile(
    r"ᵐ?(?:H|He|Li|Be|B|C|N|O|F|Ne|Na|Mg|Al|Si|P|S|Cl|Ar|K|Ca|Sc|Cr|Mn|Fe|Co|Ni|Cu|Zn|Ga|Ge"
    r"|As|Se|Br|Kr|Rb|Sr|Y|Zr|Nb|Mo|Tc|Ru|In|Sn|Sb|Te|I|Xe|Cs|Ba|Sm|Eu|Gd|Tb|Ho|Er|Lu|Re|W"
    r"|Au|Hg|Tl|Pb|Bi|Po|At|Rn|Ra|Ac|Th|U)(?![a-z])")
# By atomic number.  A mass number is about two to three times that, so "¹²In a study"
# is a note and not indium.
_ATOMIC_NUMBERS = {symbol: number for number, symbol in enumerate((
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga "
    "Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd "
    "Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac "
    "Th Pa U").split(), 1)}
# Typed after a number and one of these, a raised 2 or 3 is a power: "900 ft²".
_IMPERIAL_UNIT_RE = re.compile(rf"\d\s*(?:{any_of(word_list('number_words', 'imperial_units'))})$")
# A typed part glued digit to digit to a formatted one is a power and a citation.
_GLUED_RE = re.compile(rf"[{_UNI}]⟦SUP:\d|\d⟧[{_UNI}]")
_TYPED_DIGITS_RE = re.compile(rf"[{_UNI}](?:[⁻{_SEPARATORS}]*[{_UNI}])*")
# How far back the text before a marker is read; a whole long line would be quadratic.
_LOOK_BACK = 300

_DIGITS_RE = re.compile(rf"\s*\d{{1,3}}(?:\s*[{_SEPARATORS}]\s*\d{{1,3}})*\s*")


def _left_of(text: str, start: int) -> str:
    """The end of the line that precedes *start*."""
    window = text[max(0, start - _LOOK_BACK):start]
    return window[window.rfind("\n") + 1:].rstrip()


# A raised number after a digit is a citation after a name ("PD-L1¹⁸"), a year, a count
# or a decimal ("2019³", "week 12³", "0.69¹²"): the marker is explicit.  It is an
# exponent in the shared cases only (superscript_exponent: 10⁶, m², s⁻¹), or when the
# digits are plainly in a formula ("r = 0.8²", "1.96² × p"), a thousands figure
# ("1,024²"), a version ("1.2.3⁷") or a numbered item ("Table 2.1³").
_NUMBER_RE = re.compile(r"(?<![\d.,])\d+(?:[.,]\d+)?$")
_VERSION_RE = re.compile(r"(?<![\d.,])\d+(?:\.\d+){2,}$")
# "1e-3²", "(x-2²)": a number signed by a variable or an exponent is algebra.
_SIGNED_NUMBER_RE = re.compile(r"(?:\de|\b[a-z]|\))[-\u2212+]\d+$")
_THOUSANDS_RE = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:,\d{3})+$")
_FORMULA_LEFT_RE = re.compile(r"(?:[×·*/^√∝]|(?<![^\W\d_])[^\W\d_]\s*[=≈∝<>≤≥])\s*$")
_FORMULA_RIGHT_RE = re.compile(r"\s*[×·*/^=+−]")


def _raised_after_digit_is_citation(left: str, right: str, digits: str) -> bool:
    if superscript_exponent.is_exponent(left, digits, right):
        return False
    if _VERSION_RE.search(left) or _SIGNED_NUMBER_RE.search(left):
        return False
    m = _NUMBER_RE.search(left)
    if not m:
        return True
    if _THOUSANDS_RE.search(left) or _FORMULA_RIGHT_RE.match(right):
        return False
    before = left[:m.start()]
    return not (_FORMULA_LEFT_RE.search(before)
                or re.search(rf"\b{CONTEXT_WORDS}(?:\.\s*|\s+)$", before, re.I))


def is_mass_number(before: str, number: int, following: str) -> bool:
    """Is *number*, which an extractor marked as a note, the mass number of the element
    that follows?  The narrow rule, by atomic number: "¹²In a study" stays a note."""
    element = _NUCLIDE_RE.match(following)
    if not element or (before and not (before[-1].isspace() or before[-1] in "(/-‐‑–")):
        return False
    atomic = _ATOMIC_NUMBERS[element.group().lstrip("ᵐ")]
    return (atomic if atomic < 3 else 1.7 * atomic) <= number <= (8 if atomic < 3 else 3 * atomic)


def _is_citation(text: str, start: int, digits: str, end: int | None = None,
                 body: bool = False) -> bool:
    """Is this raised run a citation marker, rather than an exponent or a unit?

    *body* says *text* is a manuscript's body, without its reference list."""
    nums = [int(n) for n in re.findall(r"\d{1,3}", digits)]
    if not nums:
        return False
    for n in nums:
        if n < 1 or 1900 <= n <= 2099:
            return False
    left = _left_of(text, start)
    following = text[end:end + 15] if end is not None else ""
    if _CHARGE_RE.match(following):
        return False
    # A mass number is raised BEFORE its element: "¹⁸F-FDG", "(⁹⁹ᵐTc)".  The wide rule:
    # what it takes for an isotope never becomes a citation, whatever the style.
    element = _NUCLIDE_RE.match(following)
    if element and (nums[0] >= 6 or element.group()[-1] == "H" or element.group() == "He") and (
            start == 0 or text[start - 1].isspace() or text[start - 1] in "(/-‐‑–"):
        return False
    if digits in ("2", "3") and _GREEK_VARIABLE_RE.search(left):
        return False
    if superscript_exponent.is_beyond_a_note(left, nums, following):
        return False
    if not left:
        # Nothing to attach to: a marker cites something, and there is no something.
        return False
    if left[-1].isdigit():
        right = text[end:end + 3] if end is not None else ""
        if not _raised_after_digit_is_citation(left, right, digits):
            return False
    elif not (left[-1].isalpha() or left[-1] in "%.,;:)]}”’\"'"):
        return False
    tok = re.search(r"(?<![A-Za-z0-9])([A-Za-z]+)$", left)
    if tok:
        word = tok.group(1)
        unit_note = (body and str(nums[0]) in _POWERS
                     and superscript_exponent.is_unit_note(left, following, str(nums[0])))
        if superscript_exponent.is_exponent(left, digits, following if body else None):
            return False
        if len(word) == 1 and not superscript_exponent.names_a_label(
                left, text[end:end + 12] if end is not None else "", digits):
            # A single letter carries a variable, not a citation: x², y¹.
            return False
        if word.lower() in FORMULA_PREFIXES and not unit_note:
            return False
    if re.search(rf"\b{CONTEXT_WORDS}\.?\s*$", left, re.I):
        return False
    return True


def _to_ascii(raw: str) -> str:
    return re.sub(r"\s+", "", "".join(UNICODE_DIGITS.get(c, c) for c in raw))


def _convert(text: str, pattern: re.Pattern, group: int,
             keep: tuple[str, ...] = (), body_end: int = 0,
             linked: tuple[str, ...] = ()) -> tuple[str, int]:
    out: list[str] = []
    last = 0
    found = 0
    for m in pattern.finditer(text):
        digits = _to_ascii(m.group(group))
        if digits in keep or not _DIGITS_RE.fullmatch(digits):
            # Kept for read_typed, or raised but not a number: "21<sup>st</sup>", a dagger, a footnote letter,
            # "10^-5^".  Not ours to touch.
            continue
        # A link to the list proves a citation where the shape says a unit and its power.
        number = linked and re.match(r"\d+", digits)
        left = _left_of(text, m.start()) if number else ""
        proven = (superscript_exponent.follows_unit(left)
                  and link_key(left + number[0]).endswith(linked))
        body = m.start() < body_end
        split = body and superscript_exponent.split_unit_power(_left_of(text, m.start()), digits)
        if split:
            out.append(text[last:m.start()] + f"{_RAISED_DIGITS[int(split[0])]}⟦SUP:{split[1].strip()}⟧")
            last = m.end()
            found += 1
            continue
        if not (proven or _is_citation(text, m.start(), digits, m.end(), body=body)):
            continue
        out.append(text[last:m.start()])
        out.append(f"⟦SUP:{digits}⟧")
        last = m.end()
        found += 1
    out.append(text[last:])
    return "".join(out), found


def link_key(text: str) -> str:
    """The end of *text* as letters and digits, to find a linked number again."""
    text = unicodedata.normalize("NFKC", text.replace("⟦SUP:", ""))
    return "".join(c for c in text if c.isalnum())[-12:]


def _on_title_line(body: str, start: int, end: int) -> bool:
    """Is the run on a short line of its own with no punctuation, as a heading or a
    lone author name is, and not on a line that a sentence wraps onto?"""
    first = body.rfind("\n", max(0, start - 80), start) + 1
    last = body.find("\n", end, end + 80)
    last = len(body) if last < 0 and len(body) - end < 80 else last
    if last < 0 or (not first and start >= 80):
        return False
    line = body[first:last].strip()
    if not _is_title(line):
        return False
    above = body[max(0, first - 200):first].rstrip()
    above = above[above.rfind("\n") + 1:]
    below = body[last:last + 200].lstrip()
    return ((not above or above[-1] in ".!?:⟧" or _is_title(above.strip()))
            and not below[:1].islower())


def _is_title(line: str) -> bool:
    return (0 < len(line.split()) <= 6 and line[0].isupper()
            and not re.search(r"[.,;!?]", line))


def _typed_digits(body: str, start: int, end: int) -> str | None:
    """The numbers of the typed run at *start* when it reads as a citation."""
    raw = re.sub(r"⟦SUP:|⟧", "", body[start:end]).replace("⁻", "-")
    digits = _to_ascii(raw)
    if not _DIGITS_RE.fullmatch(digits):
        return None
    left = _left_of(body, start)
    # "10⁶⁻⁸": the first number already says the run is a power.
    first = re.match(r"\s*(\d*)", digits).group(1)
    if superscript_exponent.is_exponent(left, first, body[end:end + 15]) or (
            first in ("2", "3") and _IMPERIAL_UNIT_RE.search(left)):
        return None
    return digits if _is_citation(body, start, digits, end, body=True) else None


def _typed_citations(text: str):
    """The numbers of every typed run that is read as a citation."""
    for m in _TYPED_RUN_RE.finditer(text):
        if any(c in UNICODE_DIGITS for c in m.group(0)):
            digits = _typed_digits(text, *m.span())
            if digits is not None and not _on_title_line(text, *m.span()):
                yield digits


def _cites_another_way(text: str) -> bool:
    """Does *text* cite in brackets, or by author and year, at least as often as it
    types a lone "²" or "³"?  With fewer, one bracket or one work named in the prose
    of a raised-number document would cost it its citations."""
    squares = sum(digits in _POWERS for digits in _typed_citations(text))
    brackets = power_or_citation.count_bracket_citations(text)
    if brackets and brackets >= squares:
        return True
    if not squares:
        return False
    try:  # here: the author-year parser is large and only this asks for it
        from core.parse import authoryear
    except ImportError:
        import authoryear
    found = 0
    for paragraph in re.split(r"\n[ \t]*\n", text):
        # By sentence, as the search is made: it slows on a whole book, and a cut
        # anywhere else would lose the citation it falls in.
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", paragraph):
            found += len(authoryear.find_intext(sentence))
            if found >= squares:
                return True
    return False


# A raised group the extractor marked, or one still written "^3^".
_RAISED_GROUP_RE = re.compile(rf"⟦SUP:(\d[\d{_SEPARATORS}]*)⟧|\^([23](?:,\d{{1,3}})*)\^")


def _reread_marked(body: str, powers: bool) -> str:
    """What only the body can be asked about: a mass number marked as a note, a
    square and a note in one group, and "600 mg^3^".  Reference entries are not read."""
    def reread(m: re.Match) -> str:
        digits = m.group(1) or m.group(2)
        left = _left_of(body, m.start())
        following = body[m.end():m.end() + 15]
        split = superscript_exponent.split_unit_power(left, digits)
        if split:
            power = _RAISED_DIGITS[int(split[0])]
            return f"{power}⟦SUP:{split[1].strip()}⟧"
        if m.group(2):
            note = not powers and superscript_exponent.is_unit_note(left, following, digits[0])
            return f"⟦SUP:{digits}⟧" if note else m.group(0)
        # "99" and "m" raised apart: the "m" belongs to the isotope.
        if following.startswith("m"):
            following = "ᵐ" + following[1:]
        if digits.isdigit() and is_mass_number(
                body[max(0, m.start() - 1):m.start()], int(digits), following):
            return "".join(_RAISED_DIGITS[int(d)] for d in digits)
        return m.group(0)

    return _RAISED_GROUP_RE.sub(reread, body)


def read_typed(body: str, unread: list | None = None) -> str:
    """Mark the citations a manuscript's BODY types as raised characters.

    For every reader of a manuscript: Word and PDF carry "¹²³" as ordinary characters,
    and .txt and .md leave some behind ("¹," before a word, "¹⁻³").  The body only, so
    that no reference entry is ever rewritten.  A citation left as text because it
    stands on a title line is added to *unread*, so that it stays visible."""
    powers = (
        all(m.group(1) in _POWERS for m in _MARKER_RE.finditer(body))
        and all(digits in _POWERS for digits in _typed_citations(body))
        and _cites_another_way(body))
    body = _reread_marked(body, powers)

    def _mark(m: re.Match) -> str:
        raw = m.group(0)
        if not any(c in UNICODE_DIGITS for c in raw):
            return raw
        if "⟦" in raw:
            # A formatted citation keeps its own reading: typed characters before
            # it join it only when they are a citation themselves ("τ²" is not).
            typed = _TYPED_DIGITS_RE.match(raw)
            if _GLUED_RE.search(raw) or (
                    typed and _typed_digits(body, m.start(), m.start() + typed.end()) is None):
                return raw
        split = superscript_exponent.split_unit_power(_left_of(body, m.start()), _to_ascii(raw))
        if split:
            return f"{raw[0]}⟦SUP:{split[1]}⟧"
        digits = _typed_digits(body, *m.span())
        if digits is None:
            return raw
        if not _on_title_line(body, *m.span()):
            # Only a word or a bracket is squared: ".²" and ",²" cite.
            left = _left_of(body, m.start())[-1:]
            if powers and (left.isalpha() or left in (")", "]", "}")):
                return raw
            return f"⟦SUP:{digits}⟧"
        if unread is not None:
            unread.append({"marker_raw": raw, "reason": "raised_on_title_line",
                           "context": _left_of(body, m.start()) + raw})
        return raw

    return _TYPED_RUN_RE.sub(_mark, body)


def convert(text: str, *, manuscript: bool = False,
            linked: tuple[str, ...] = ()) -> tuple[str, bool]:
    """Turn every superscript citation the document spells out into a ⟦SUP:n⟧ marker.

    Returns the rewritten text, and whether the document actually spelled any out.  That
    second value is what decides whether a low reference coverage can be trusted: a file
    that wrote its raised digits down is not blind, whatever its extension says, and a
    file that wrote none is — because "this paper does not cite by superscript" and
    "this paper's superscripts were flattened on the way here" look identical from here,
    and only the first is safe to assume.

    A *manuscript* that cites in brackets or by author and year keeps a lone typed "²" or
    "³" as typed here: ``read_typed`` decides about it once the reference list is cut off.
    """
    keep = _POWERS if manuscript and _cites_another_way(text) else ()
    total = 0
    for pattern, group in ((_UNICODE_SUP_RE, 0), (_HTML_SUP_RE, 1), (_PANDOC_SUP_RE, 1)):
        # Markup is gone before read_typed sees the text, so what only a body can say
        # ("600 mg<sup>3</sup>") is asked here, above the reference list's heading.
        body_end = 0
        if manuscript and group:
            body_end = max((h.start() for h in superscript_exponent.REFERENCES_HEADING_RE.finditer(text)), default=0)
        text, found = _convert(text, pattern, group, keep if group == 0 else (), body_end, linked)
        total += found
    return text, total > 0
