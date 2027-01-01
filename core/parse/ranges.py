#!/usr/bin/env python3
# core/parse/ranges.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Numeric citation-range primitives: the dash class, the number run, and range expansion."""
import re
import warnings


# Every dash a typesetter uses to join two citation numbers into a range.  A house style
# picks one and never says which: ACS sets "11−18" with a MINUS SIGN, Nature an en dash,
# a submitted manuscript a plain hyphen — and all three mean "11 through 18".  A dash
# missing from this class does not raise a range we cannot read; it CUTS the range at the
# first number, and the works behind the dash are lost in silence.  One class, so the
# next dash is added once rather than in the dozen regexes that read a marker.
# (The hyphen is last: a character class needs no escaping there.)
RANGE_DASHES = "–—−‐‑-"
# The number run inside a marker: "5", "4,5", "11−18", "8,13,28".
NUMBER_RUN = rf"\d{{1,3}}(?:\s*[,{RANGE_DASHES}]\s*\d{{1,3}})*"


def _expand_numbers(raw: str) -> list[int]:
    """'12-18' -> [12..18]; '1,3,5' -> [1,3,5]; mixed supported.
    Emits a UserWarning (and skips the token) for reverse-order or
    suspiciously wide ranges — both are silent data-loss without this."""
    nums: list[int] = []
    for part in re.split(r"\s*[,;]\s*", raw.strip()):
        m = re.match(rf"^(\d+)\s*[{RANGE_DASHES}]\s*(\d+)$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > b:
                warnings.warn(
                    f"marker range skipped (reverse order): {part!r}",
                    UserWarning, stacklevel=3)
            elif b - a >= 200:
                warnings.warn(
                    f"marker range skipped (suspiciously wide, {b - a + 1} items): {part!r}",
                    UserWarning, stacklevel=3)
            else:
                nums.extend(range(a, b + 1))
        elif part.isdigit():
            nums.append(int(part))
    return nums


_DOUBLE_NUMBER = re.compile(r"(\d{1,4})\s*[-/&,]\s*(\d{1,4})")


def double_number_against_its_part(first: str, second: str) -> bool:
    """Whether one side is a double issue or volume and the other one of its numbers.

    Providers register "3-4" as "3" (or "4"): the single number is no evidence
    against the double one, nor proof of it.
    """
    for double, single in ((first, second), (second, first)):
        numbers = _DOUBLE_NUMBER.fullmatch(double)
        if (
            numbers is not None and single.isdecimal()
            and int(numbers[2]) == int(numbers[1]) + 1
            and int(single) in (int(numbers[1]), int(numbers[2]))
        ):
            return True
    return False


_ROMAN_NUMBER = re.compile(
    r"(?=[mdclxvi])m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})", re.IGNORECASE)
_ROMAN_DIGITS = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def roman_in_arabic_digits(number: str) -> str:
    """A well-formed Roman number in Arabic digits ("XLI" -> "41"); any other text unchanged."""
    if _ROMAN_NUMBER.fullmatch(number) is None:
        return number
    digits = [_ROMAN_DIGITS[letter] for letter in number.casefold()]
    return str(sum(
        -digit if digit < following else digit
        for digit, following in zip(digits, [*digits[1:], 0])))
