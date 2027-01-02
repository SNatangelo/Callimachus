#!/usr/bin/env python3
# core/parse/superscript_exponent.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""When a raised number is an exponent rather than a citation.

An explicit superscript marker (a DOCX run, ``^1^``, ``<sup>1</sup>``, ``¹``) after
a name, a number, a year or a sample size is a citation: "PD-L1¹", "HER2²",
"2019³", "(n = 305)⁷".  It is NOT one in exactly four shapes, which every reader of
a raised number shares:

* after a base 10 ("10⁶", "×10⁶");
* after a unit of a closed list, raised to 2 or 3 ("m²", "cm³", "mm²"), except that
  the body of a manuscript reads a raised 3 as a note after a quantity of a unit
  nothing is cubed in ("600 mg³"; see is_unit_note);
* a negative exponent ("s⁻¹", "mL⁻¹");
* a 2 after "χ" or "chi", the name of the test ("χ²").

Nothing else is guessed: a raised number is not refused because of what it follows.
"""

from __future__ import annotations

import re

try:
    from core.parse.parsing_common import RANGE_DASHES
    from core.parse.raised_style import reads_new
    from core.parse.word_lists import any_of, word_list
except ImportError:  # standalone use, as the extractors allow
    from parsing_common import RANGE_DASHES
    from raised_style import reads_new
    from word_lists import any_of, word_list

# A raised number right after a "10" base or after one of these units is an exponent.
_EXPONENT_BASE_RE = re.compile(r"(?:^|[\s\u00d7x\u00b7])10$")
UNIT_TOKENS = word_list("number_words", "units_before_a_power")
_EXPONENT_UNIT_RE = re.compile(
    r"(?:^|[\d\s/\u00b7(])(?:" + "|".join(map(re.escape, UNIT_TOKENS)) + r")$"
)
# "The \u03c7\u00b2 test", "Chi\u00b2"; after "tai chi" the number cites.
_CHI_RE = re.compile(
    r"(?i)(?<![\w\-\u2010\u2011])"
    + "".join(rf"(?<!\b{re.escape(word)}\s)" for word in word_list("number_words", "words_before_another_chi"))
    + rf"(?:{any_of(word_list('number_words', 'names_of_chi_squared'))})$")
_EXPONENT_RE = re.compile(r"[\u2212\-\u2013]?\d+")
_UNIT_POWERS = {"2", "3"}
# "(n = 305)", "(N=1,024)": the closed sample size a marker may follow.
_SAMPLE_SIZE_RE = re.compile(r"\(\s*[nN]\s*=\s*[\d.,\s]+\)\s*$")


# A quantity of a unit that is not squared or cubed.  Lengths stay out (m², cm³), and so
# does the millisecond (ms² is a spectral power).
_NO_POWER_QUANTITY_RE = re.compile(
    rf"\d\s*(?:{any_of(word_list('manuscript_words', 'units_never_squared'))})$")
# The unit or the calculation goes on, so it is one after all: "mg²/dL²", "2 s² + 1".
_UNIT_GOES_ON_RE = re.compile(r"\s*(?:[/\u00b7\u22c5\u00d7*^=+]|per\s+k?Hz\b)")
# A sentence that speaks of squares gives its value in the square of the unit: "mean squared
# error", "variance", "\u03c3\u00b2 = 16 mg\u00b2", "sum of squares", "power spectral density".
_SQUARES_RE = re.compile(
    rf"(?i){any_of(word_list('number_words', 'beginnings_of_squared_values'))}")
# A mass or a count per length, without the power of the length, is no unit: in
# "kg/m²,²⁴" the first number is the square.  "N/m²,³" can be two notes and stays.
_PER_LENGTH_RE = re.compile(
    rf"(?:\b(?:{any_of(word_list('number_words', 'amounts_per_length'))})\s?/\s?(?:mm|cm|m)|/\s?1\.73\s?m)$")
_POWER_THEN_NOTE_RE = re.compile(rf"([23])\s*,\s*(\d[\d\s,{RANGE_DASHES}]*)")


# The line that opens a reference list.
REFERENCES_HEADING_RE = re.compile(
    r"(?im)^[ \t#*]*(?:"
    + any_of(word_list("section_headings", "references_on_a_line_after_raised_numbers"), " ")
    + r")[ \t*:]*$")
def is_unit_note(preceding: str, following: str, marker: str = "3") -> bool:
    """Is a raised 3 here a note after a quantity ("600 mg\u00b3"), not a cube?

    A square is common where a cube is not: a raised 2 stays a power.  Only for a
    document that cites by raised numbers without links (raised_style)."""
    return (reads_new() and marker != "2"
            and bool(_NO_POWER_QUANTITY_RE.search(preceding))
            and not _UNIT_GOES_ON_RE.match(following)
            and not _SQUARES_RE.search(preceding))


def split_unit_power(preceding: str, digits: str) -> tuple[str, str] | None:
    """(power, note) of one raised group that holds both, "kg/m" + "2,24"."""
    m = _POWER_THEN_NOTE_RE.fullmatch(digits)
    if not (reads_new() and m and _PER_LENGTH_RE.search(preceding)):
        return None
    return m.group(1), m.group(2)


def follows_unit(preceding: str) -> bool:
    """Does a number raised here follow a unit ("mg³"), where only a link proves a note?"""
    return bool(_EXPONENT_UNIT_RE.search(preceding))


def is_exponent(preceding: str, marker: str, following: str | None = None) -> bool:
    """Is the raised ``marker`` after ``preceding`` an exponent (see module docs)?

    Only a reader of a manuscript's body knows ``following``: reference entries and
    sources keep the plain unit rule."""
    if not _EXPONENT_RE.fullmatch(marker):
        return False
    if _EXPONENT_BASE_RE.search(preceding) or marker == "2" and _CHI_RE.search(preceding):
        return True
    if not _EXPONENT_UNIT_RE.search(preceding):
        return False
    if marker in _UNIT_POWERS:
        return following is None or not is_unit_note(preceding, following, marker)
    return marker[0] in "\u2212-\u2013"


# Above this a raised number is read as a note number only where it cannot be the mass
# number of a nuclide ("U\u00b2\u00b3\u2075", "lutetium\u00b9\u2077\u2077", "\u00b9\u2077\u2077Lu").
MASS_NUMBER_FLOOR = 150
# Lowest and highest mass number in use for each element that has one above the floor.
_NUCLIDES = {
    "Sm samarium": (151, 153), "Eu europium": (151, 156), "Gd gadolinium": (151, 160),
    "Tb terbium": (151, 161), "Dy dysprosium": (154, 166), "Ho holmium": (163, 167),
    "Er erbium": (160, 172), "Tm thulium": (165, 173), "Yb ytterbium": (166, 178),
    "Lu lutetium": (169, 179), "Hf hafnium": (170, 184), "Ta tantalum": (175, 184),
    "W tungsten": (176, 188), "Re rhenium": (181, 190), "Os osmium": (182, 194),
    "Ir iridium": (184, 194), "Pt platinum": (188, 198), "Au gold": (193, 199),
    "Hg mercury": (194, 206), "Tl thallium": (199, 205), "Pb lead": (200, 214),
    "Bi bismuth": (203, 214), "Po polonium": (206, 218), "At astatine": (209, 211),
    "Rn radon": (210, 222), "Fr francium": (221, 223), "Ra radium": (223, 228),
    "Ac actinium": (225, 228), "Th thorium": (227, 234), "Pa protactinium": (231, 234),
    "U uranium": (230, 239), "Np neptunium": (235, 239), "Pu plutonium": (236, 244),
    "Am americium": (240, 243), "Cm curium": (240, 250), "Cf californium": (248, 254),
}
_MASS_NUMBERS = {
    word.casefold(): span for names, span in _NUCLIDES.items() for word in names.split()}
_ELEMENT = "(?:" + "|".join(
    f"{symbol}|[{name[0].upper()}{name[0]}]{name[1:]}"
    for symbol, name in map(str.split, _NUCLIDES)) + ")"
_ELEMENT_BEFORE_RE = re.compile(rf"(?<![A-Za-z])({_ELEMENT})[-\u2010-\u2013]?$")
_ELEMENT_AFTER_RE = re.compile(rf"[-\u2010-\u2013]?({_ELEMENT})(?![A-Za-z])")
# "2^256^" is a power of two; "week 12^151^" is a note.
_POWER_OF_TWO_RE = re.compile(r"(?<![\w.,\-\u2010-\u2013])2$")


def is_beyond_a_note(preceding: str, numbers: list[int], following: str = "") -> bool:
    """Is one of the raised ``numbers`` too high to be a note between these texts?

    A long reference list goes past 150, so a high number is refused only where it is a
    mass number of the element printed next to it, or a power of two."""
    high = [number for number in numbers if number > MASS_NUMBER_FLOOR]
    if not high:
        return False
    preceding = preceding[-40:]
    if _POWER_OF_TWO_RE.search(preceding):
        return True
    for element in (_ELEMENT_BEFORE_RE.search(preceding), _ELEMENT_AFTER_RE.match(following)):
        if element:
            low, top = _MASS_NUMBERS[element.group(1).casefold()]
            if any(low <= number <= top for number in high):
                return True
    return False


# Right after the power.  A hyphen, a dash, "/" and "\u00b7" (a decimal point in some
# journals) are prose: "65\u2077-year", "40\u2077/day".
_SIGN_AFTER_RE = re.compile(r"\s*[=\u00d7\u2248~+\u2212]")
# Before the number only "\u00d7": "n = 65\u2077" and "~40\u2074" are cited counts.
_SIGN_BEFORE_RE = re.compile(r"(?:\u00d7\s*|(?<![A-Za-z])O\([^()]*)$")


def is_plausible_power(before: str, base: str, power: int, following: str) -> bool:
    """Would anyone write ``base`` to this ``power``?  A square, a cube, a power of 2
    or 10, or one standing in a calculation; "aged 65\u2077" is a note."""
    return (str(power) in _UNIT_POWERS or base in ("2", "10")
            or bool(_SIGN_AFTER_RE.match(following) or _SIGN_BEFORE_RE.search(before)))


def follows_quantity_unit(preceding: str) -> bool:
    """Does ``preceding`` end in a number and a listed unit ("2.0 m", "5 mg")?"""
    return bool(re.search(
        r"\d\s*(?:" + "|".join(map(re.escape, UNIT_TOKENS)) + r")$", preceding))


def closes_sample_size(preceding: str, marker: str = "") -> bool:
    """Does ``preceding`` end in a closed sample size such as "(n = 305)", that a raised
    ``marker`` annotates?  A raised 2 or 3 after one reads as the square or the cube of
    the count ("(n=45)\u00b2"), not as a note, and no sample size is cited by it."""
    return bool(_SAMPLE_SIZE_RE.search(preceding)) and marker not in _UNIT_POWERS


# Three words in a row, the last two of them whole words.
_PROSE_TAIL_RE = re.compile(r"(?<![^\s(])[A-Za-z]+ +[A-Za-z]{2,} +[A-Za-z]{2,}$")


def closes_prose(preceding: str, following: str, marker: str = "") -> bool:
    """Does the raised number close running words, whatever formula stood earlier
    ("(R\u00b2 = 0.91) in the validation set\u2074")?  Not "y = head\u00b9 + bias", nor the square
    of a formula in words ("BMI = weight divided by height\u00b2")."""
    if marker in _UNIT_POWERS and re.search(r"[=\u2248]", re.sub(r"\([^()]*\)", " ", preceding)):
        return False
    words = _PROSE_TAIL_RE.search(preceding)
    return (bool(words)
            and not re.match(r"\s*[=+\u00f7\u00d7\u22c5\u2211*^(\[_]", following)
            and not re.search(r"[=+\u00f7\u00d7\u22c5\u2211]\s*$", preceding[:words.start()]))


_CLOSED_PAREN_RE = re.compile(r"\(([^()]*)\)\s*$")
# An arithmetic operator inside the parenthesis ("(alpha2 + beta)", "(a \u00d7 b)", "(x - 1)")
# makes it a formula; "=", "/" and the dash of a range ("0.51-0.74") do not.
_FORMULA_OPERATOR_RE = re.compile(r"[+\u00d7*^\u00f7\u221a]|\s[-\u2212]\s")
_ANNOTATION_WORD_RE = re.compile(r"[A-Za-z\u00c0-\u024f]{2,}")


def closes_annotation(preceding: str) -> bool:
    """Does ``preceding`` end in a parenthetical annotation of a quantity, such as
    "(HR=0.69)", "(n=45)", "(75 mg/m2)" or "(HR 0\u00b769, 95% CI 0\u00b751-0\u00b774)"?

    Its content names something (a word of two or more letters) and gives a number, and
    holds no arithmetic operator.  An algebraic expression, "(a+b)", "(x-1)", "(head +
    bias)", "(alpha2 + beta)", is not a note on a quantity, and a raised number after it
    stays an exponent or a formula index."""
    m = _CLOSED_PAREN_RE.search(preceding)
    if not m:
        return False
    content = m.group(1)
    if _FORMULA_OPERATOR_RE.search(content):
        return False
    return bool(_ANNOTATION_WORD_RE.search(content) and re.search(r"\d", content))


_LABEL_LETTER_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,})\s+[A-Z]$")
# The words that name a class by a capital letter: "phase I", "vitamin D", "hepatitis B".
# Any other word before a capital ("matrix A", "group B", "time T", "with R") leaves it
# a variable or a statistic symbol (R\u00b2, I\u00b2).
LABEL_WORDS = frozenset(word_list("number_words", "labels_before_a_capital"))
# "R\u00b2 = 0.91", "I\u00b2 of 12%": a value follows, so the raised number is a power.
_VALUE_AFTER_RE = re.compile(r"\s*(?:[=\u2248<>\u2264\u2265]|of\s+[-\u2212]?\d)")
_ANY_LABEL_LETTER_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,})\s+[A-Z]$")
# A function word before the capital ("scales as T\u2074", "the factor of N\u2075") makes it a variable.
_FUNCTION_WORDS = frozenset(word_list("number_words", "words_before_a_variable"))
_LONE_LETTER_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]$")


def names_a_label(preceding: str, following: str = "", marker: str = "") -> bool:
    """Is a lone final letter a label ("phase I", "vitamin D", "influenza A") or a unit
    ("2.0 m")?

    For a raised 2 or 3, the only numbers that read as a square or a cube, a label is a
    capital after a word of the closed list ``LABEL_WORDS``, never one that a value
    follows ("type I = 3", "stage B of 12"); a bare variable ("x", "of x", "R", "matrix
    A") is neither.  Any other raised number cannot be a power of a letter, so a capital
    after a word of two letters or more is a label ("influenza A", "protein C").
    """
    if marker in _UNIT_POWERS:
        label = _LABEL_LETTER_RE.search(preceding)
        if (label and label.group(1).lower() in LABEL_WORDS
                and not _VALUE_AFTER_RE.match(following)):
            return True
    elif ((label := _ANY_LABEL_LETTER_RE.search(preceding))
            and label.group(1).lower() not in _FUNCTION_WORDS
            and not _VALUE_AFTER_RE.match(following)):
        return True
    return follows_quantity_unit(preceding)


def is_variable_power(preceding: str, following: str, marker: str) -> bool:
    """Is a raised 2 or 3 after a lone letter the square or cube of a variable or
    symbol ("R\u00b2 of 0.85", "matrix A\u00b2", "space R\u00b3"), and not a label's note?"""
    return (marker in _UNIT_POWERS and bool(_LONE_LETTER_RE.search(preceding))
            and not names_a_label(preceding, following, marker))
