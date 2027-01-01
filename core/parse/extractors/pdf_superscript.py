#!/usr/bin/env python3
# core/parse/extractors/pdf_superscript.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Superscript reading for PDF extraction: oracle, citation conversion, detached superscripts."""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse import parsing_common, superscript_exponent
    from core.parse.extractors import superscript
except ImportError:
    import parsing_common
    import superscript
    import superscript_exponent

try:
    from core.parse.extractors.pdf_text_cleanup import _normalize_ligatures
except ImportError:  # pragma: no cover - direct-execution import path
    from pdf_text_cleanup import _normalize_ligatures


# A raised digit that is a unit or a function tail is not a citation, and that is true
# of every format — so the list lives with the other superscript reading, next door.
_SUP_FORMULA_PREFIXES = superscript.FORMULA_PREFIXES


_SUP_CONTEXT_WORDS = superscript.CONTEXT_WORDS


# The dash that joins two citation numbers into a range — every shape of it.
_DASH = parsing_common.RANGE_DASHES


def _paren_content_before(line: str, close_idx: int) -> str | None:
    depth = 0
    for i in range(close_idx, -1, -1):
        ch = line[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth == 0:
                return line[i + 1:close_idx]
    return None


# How much text to the left of a candidate is used to locate it in the PDF's own
# glyph stream.  Long enough to land on one spot, short enough to survive the small
# differences between the extractor's text and the raw spans.
_SUP_ORACLE_CONTEXT = 12


# What separates a base from the expression around it.  A hyphen is deliberately not
# here: "SARS-CoV-2" and "HIV-1" spell a name with one, they do not compute anything.
_MATH_OPERATOR_RE = re.compile(r"[=+*/^±×·⋅<>≈≤≥~]")


def _superscript_oracle(path: str):
    """The glyph oracle of *path*, or ``None`` when the document does not answer
    (see ``_superscript_reading`` for the reason)."""
    return _superscript_reading(path)[0]


def _superscript_reading(path: str):
    """What the PDF itself says about which digits are raised.

    ``_convert_pdf_superscripts`` reconstructs citation markers from plain text, where
    a superscript is indistinguishable from any other digit — hence its long tail of
    guards (decimals, clock fields, formula prefixes).  But the document *knows*: a
    citation marker is a span with the superscript flag set, in a smaller font, while
    the 2 of "BRCA2" and the 35 of "P = .35" sit in ordinary spans.

    Returns ``(chars, bits)`` — the glyph stream with whitespace removed, and one bit
    per character saying whether it was raised — or ``None`` when the document does
    not answer.  Whitespace goes because the extractor's text and the raw spans
    disagree about it constantly; everything else lines up.

    This stream is not read, it is *looked up* — by the body text, keyed on the
    characters to the candidate's left (see ``_oracle_denies_superscript``).  So it
    must be spelled the way that text is spelled, and postprocess() rewrites the text
    before the lookup: soft hyphens go, ligatures expand, NFC composes, and words
    broken across a line are rejoined.  Each of those is mirrored here.  Dehyphenation
    is the one that bites hardest, because it is invisible: the glyphs hold
    "acad-emy.311", the body holds "academy.311", the key matches nothing, and the
    oracle answers "I cannot locate it" — which reads exactly like "not raised".  On
    7-135-krishnamurthy that silently cost 11 footnotes, all of them past the 150
    ceiling, where an unlocatable candidate is dropped.

    Returns ``(oracle, no_raised)``.  ``oracle`` is None when the document does not
    answer.  ``no_raised`` is True only when the PDF has a text layer and reports NO
    raised digit in the whole document: it cites some other way (brackets), and no
    text guess may create a superscript citation in it.  A PDF that cannot be opened,
    or has no text layer at all (a scan), is not evidence either way: ``(None, False)``."""
    try:
        import pymupdf as fitz
    except ImportError:
        return None, False
    try:
        doc = fitz.open(path)
    except Exception:
        return None, False
    buf: list[str] = []
    bits = bytearray()
    saw_superscript_digit = False

    def _drop_last() -> None:
        del bits[len(bits) - len(buf.pop()):]

    try:
        for page in doc:
            try:
                page_dict = page.get_text("dict")
            except Exception:
                continue
            for block in page_dict.get("blocks", ()):
                # True when the previous glyph line broke a word across it; the next
                # letter we see closes the break and the hyphen goes, exactly as
                # _dehyphenate does to the text that will look this stream up.  Reset
                # per block: a block boundary is a paragraph break in the extracted
                # text, and _dehyphenate does not join across one either.
                wrapped = False
                for line in block.get("lines", ()):
                    for span in line.get("spans", ()):
                        raised = bool(span.get("flags", 0) & 1)
                        for ch in span.get("text", ""):
                            if ch.isspace() or ch == "\xad":
                                continue
                            # Normalize per character, so a ligature expanding to two
                            # characters keeps its bits aligned with the text.
                            norm = _normalize_ligatures(unicodedata.normalize("NFC", ch))
                            if wrapped:
                                wrapped = False
                                if norm[:1].isalpha():
                                    _drop_last()
                            buf.append(norm)
                            bits.extend((1 if raised else 0,) * len(norm))
                            if raised and ch.isdigit():
                                saw_superscript_digit = True
                    wrapped = (len(buf) >= 2 and buf[-1] == "-"
                               and buf[-2][-1:].isalpha())
    except Exception:
        return None, False
    finally:
        try:
            doc.close()
        except Exception:
            pass
    if not saw_superscript_digit:
        return None, bool(buf)
    return ("".join(buf), bits), False


def _oracle_denies_superscript(oracle, line: str, start: int, digits: str) -> bool:
    """True when the PDF says these digits are NOT raised — so they are a number, not
    a citation marker.

    The candidate is located by the text immediately to its left, which is what tells
    "P = .35" apart from the AMA marker in "…all cases.35": same digits after a dot,
    different glyphs.  Fails open — an unlocatable candidate is left to the heuristic —
    and a candidate that is raised ANYWHERE it occurs is kept, so the veto only ever
    removes a marker the document itself contradicts.

    Only the DIGITS have to be raised.  A list of markers is not necessarily set as one
    raised run: "actions9,10" carries the 9 and the 10 raised at 7pt while the comma
    between them is the body font at 11pt, unraised.  Demanding that the separator be
    raised too would let the document deny its own citation."""
    chars, bits = oracle
    context = re.sub(r"\s+", "", line[max(0, start - _SUP_ORACLE_CONTEXT):start])
    if len(context) < 2:
        return False
    key = context + digits
    digit_offsets = [j for j, ch in enumerate(digits) if ch.isdigit()]
    denied = False
    i = chars.find(key)
    if i < 0:
        return False
    while i >= 0:
        digit_at = i + len(key) - len(digits)
        if all(bits[digit_at + j] for j in digit_offsets):
            return False
        denied = True
        i = chars.find(key, i + 1)
    return denied


def _oracle_confirms_superscript(oracle, line: str, start: int, digits: str) -> bool:
    """True when the PDF says these digits are raised and the glyph before them is not.

    The mirror image of the veto, and the only place the oracle is allowed to ADD a
    marker rather than remove one — because it is the only place where the text cannot
    even form the question.  The heuristic requires a marker to sit directly behind a
    letter or a punctuation mark, and that rule is what keeps "27.1" and "10-5" out, so
    where the typesetting takes a different shape it never proposes the candidate at all
    and the veto never gets to see it.  Two such shapes reach us::

        running CheckM v1.2.2³¹ on all the genomes   ->   ...CheckM v1.2.231 on all...
        concentrated in the past decades¹˒²          ->   ...past decades 1 , 2. Across...

    In the first the marker is glued to a version number and arrives as one run of
    digits; in the second the group is spaced out and left detached from the word it
    belongs to.  The glyphs know exactly what happened in both: the digits are raised,
    what precedes them is not.

    Demanding that the preceding glyph be UNRAISED does not by itself rule out an
    exponent ("10⁶" raises a digit after a flat one too), so the caller that can meet
    one must still rule it out on its own: a version is a word with digits in it, an
    exponent is only digits.  Every occurrence in the document must agree; one that
    contradicts is enough to leave the digits alone."""
    chars, bits = oracle
    context = re.sub(r"\s+", "", line[max(0, start - _SUP_ORACLE_CONTEXT):start])
    if len(context) < 2:
        return False
    key = context + digits
    digit_offsets = [j for j, ch in enumerate(digits) if ch.isdigit()]
    i = chars.find(key)
    if i < 0:
        return False
    confirmed = False
    while i >= 0:
        digit_at = i + len(key) - len(digits)
        raised = all(bits[digit_at + j] for j in digit_offsets)
        base_is_flat = digit_at > 0 and not bits[digit_at - 1]
        if not (raised and base_is_flat):
            return False
        confirmed = True
        i = chars.find(key, i + 1)
    return confirmed


def _date_carries_its_note(base: str, group: str, notes) -> bool:
    """Is this a date with a footnote welded to it, rather than a power?

    "…the United States in 1795145 and the United Kingdom in 1871146 providing for free
    navigation…" — two treaty dates, each carrying its note.  Extraction glues them into
    one run of digits, and the glued pass declines a base with no letters in it because
    that is exactly the shape of an exponent: "10⁶" is a flat base under raised digits
    too, and the glyphs cannot tell the two apart.  Nor can they be told apart by how
    the paper cites: an exponent is not a citation style, it is arithmetic, and it lives
    happily alongside any of them.

    What tells them apart is the document's own footnote apparatus.  Reading a note
    number off the page is not a guess about the document, it is the document — the same
    kind of evidence as the raised bits — and a paper that PRINTS a note 145 at the foot
    of a page is not raising 1795 to the 145th power.  So three things must hold, and
    all three are read, not assumed:

      * the document has a numbered apparatus at all (a physics paper has none, so this
        can never fire there — which is where the exponents live);
      * every number offered is one that apparatus actually defines;
      * the base is a DATE, not a quantity.  This is what keeps "10⁵" out of a medical
        paper that has both five footnotes and exponents — fmed is exactly that — and it
        costs nothing, because a date is the only thing this shape has ever turned out
        to be.  Nobody raises a year to a power.
    """
    if not notes:
        return False
    digits = re.sub(r"\s+", "", group)
    if not base.endswith(digits):
        return False
    stem = base[:-len(digits)]
    if not (len(stem) == 4 and stem.isdigit() and 1000 <= int(stem) <= 2099):
        return False
    nums = [int(x) for x in re.findall(r"\d{1,3}", digits)]
    return bool(nums) and all(n in notes for n in nums)


def _glyphs_raise_a_citation(oracle, line: str, start: int, group: str,
                             linked: tuple[str, ...] = ()) -> bool:
    """The PDF raises these digits off a flat glyph and they are not an exponent.

    The glyphs are the document's own word and are asked before any shape of the text
    (the token before, a closing parenthesis with "=" in it, a "%"): "KRAS G12C¹⁰",
    "V600E¹¹,¹²", "CheckMate 227⁹", "45%³", "(HR=0.69)³".  Only an exponent, as
    superscript_exponent defines it, and a function tail ("sin²") stay out."""
    norm = "".join(group.split())
    # The same limits as the text readers: "U^235^" is no note number, "R^2^ of 0.85" is
    # the statistic R-squared, "area A^2^" a square.
    if superscript_exponent.is_beyond_a_note(
            line[:start], [int(n) for n in re.findall(r"\d{1,3}", norm)]):
        return False
    if superscript_exponent.is_variable_power(line[:start], line[start + len(group):], norm):
        return False
    if not _oracle_confirms_superscript(oracle, line, start, norm):
        return False
    number = linked and re.match(r"\d+", norm)
    if (number and superscript_exponent.follows_unit(line[:start])
            and superscript.link_key(line[:start] + number[0]).endswith(linked)):
        return True  # a link to the list: a citation, not a power of the unit
    following = line[start + len(group):]
    if superscript_exponent.is_exponent(line[:start], norm, following):
        return False
    if norm == "3" and superscript_exponent.is_unit_note(line[:start], following, norm):
        return True  # "600 mg³": no power of this unit
    tail = re.search(r"([A-Za-z]+)$", line[:start])
    return not (tail and tail.group(1).lower() in _SUP_FORMULA_PREFIXES)


def _closes_a_bracket_list(line: str, start: int, end: int) -> bool:
    """Is the number at ``line[start:end]`` the last of a list inside a bracket pair
    that opens before it and closes right after it?"""
    before, after = line[:start], line[end:].lstrip()
    for opener, closer in (("[", "]"), ("(", ")")):
        if before.rfind(opener) > before.rfind(closer) and after.startswith(closer):
            return True
    return False


def _convert_pdf_superscripts(
    body: str, oracle=None, notes=None, *, no_raised_glyphs: bool = False,
    linked: tuple[str, ...] = (),
) -> str:
    """Convert bare numbers in PDF-extracted body text into ⟦SUP:n⟧ markers.

    *notes* is the document's footnote apparatus (a mapping keyed by note number), or
    None where it has none; see _date_carries_its_note for the one thing it decides.

    *no_raised_glyphs* is the glyph reader's answer that the whole document raises no
    digit: it cites some other way, so the text creates no superscript at all.
    """
    if no_raised_glyphs:
        return body
    lines = body.split("\n")
    converted: list[str] = []
    for line in lines:
        stripped = line.strip()
        if re.fullmatch(r"\d{1,3}", stripped):
            converted.append(line)
            continue
        # A line opening on a numbered thing — "14.16 of the US-Mexico-Canada
        # Agreement", "3.1 Introduction" — must not read that number as a marker.
        # Only that number: the rule used to drop the WHOLE line, and a line is not
        # a unit of meaning, it is where the type happened to wrap.  GroJIL breaks a
        # sentence mid-clause ("…is Article / 14.16 of the … (USMCA).80 This…"), so an
        # article number at the margin silently took a footnote sixty characters away
        # down with it — a marker the rules below read correctly the moment they are
        # allowed to see it.  Guard the span, not the line.
        lead = re.match(r"^\d{1,2}\.\d+", stripped)
        guard_end = (line.index(stripped) + lead.end()) if lead else 0

        def _maybe_sup(m: "re.Match") -> str:
            if m.start(1) < guard_end:
                return m.group(0)
            group = m.group(1)
            nums = [int(x) for x in re.findall(r"\d{1,3}", group)]
            if not nums:
                return m.group(0)
            for n in nums:
                if n < 1 or 1900 <= n <= 2099:
                    return m.group(0)
            start = m.start(1)
            raised = "".join(group.split())
            split = superscript_exponent.split_unit_power(line[:start], raised)
            if split and oracle is not None and _oracle_confirms_superscript(oracle, line, start, raised):
                return ("²" if split[0] == "2" else "³") + f"⟦SUP:{split[1].strip()}⟧"
            # The glyphs come first: a number the PDF raises, off a flat glyph, is a
            # citation after any token (a letter, a number, "%", a closing bracket) and
            # whatever the text guards below make of its shape.  What they never
            # overrule is an exponent, which is raised too.
            if oracle is not None and _glyphs_raise_a_citation(oracle, line, start, group, linked):
                return f"⟦SUP:{''.join(group.split())}⟧"
            # No glyph confirms it from here on: the text alone decides, and a number
            # glued to "%" is a percentage, never a marker.
            if start >= 1 and line[start - 1] == "%":
                return m.group(0)
            end_of_group = m.end(1)
            if line[end_of_group:end_of_group + 1] == "%":
                return m.group(0)
            # "[1;2]", "(4;7)": a semicolon list closed by its bracket cites every number.
            if start >= 1 and line[start - 1] == ";" and _closes_a_bracket_list(
                    line, start, end_of_group):
                return m.group(0)
            # A number welded to a word can be an identifier or a version.
            # Digits glued to a comma that itself follows a digit continue that
            # number: a thousands separator ("1,332"), a decimal comma ("12,5
            # mesi", "3,5 mg"), or the next item of a list typed without a space
            # ("[2,7]", "doses of 5,10 mg", "Table 2,3").  Read as a marker, the
            # decimal cites a real reference and the bracket list loses its first
            # number.  Only observed raised glyphs disambiguate these shapes.
            attached = start > 0 and line[start - 1].isalnum()
            glued_after_number = (
                start >= 2 and line[start - 1] == "," and line[start - 2].isdigit()
            )
            if (attached or glued_after_number) and not (
                oracle is not None and _oracle_confirms_superscript(
                    oracle, line, start, re.sub(r"\s+", "", group)
                )
            ):
                return m.group(0)
            # 150 is a guess about how many notes a paper may have, and a law review
            # settles it: 7-135-krishnamurthy carries 418, so the ceiling alone made
            # every marker past 150 unreadable and left 268 of its references cited by
            # nobody — the parser deciding the document was wrong about its own
            # footnotes.  The number cannot be raised to a better guess either; what a
            # count is plausible depends on the document, and the document is what the
            # glyphs report.  So above the ceiling the text no longer decides: the
            # digits must be RAISED for the marker to stand.  (Below it nothing
            # changes — the ceiling was never what kept ordinary prose numbers out;
            # the lookbehind and the guards below are.)
            if any(n > superscript_exponent.MASS_NUMBER_FLOOR for n in nums):
                if superscript_exponent.is_beyond_a_note(line[:start], nums) or not (
                        oracle is not None and _oracle_confirms_superscript(
                            oracle, line, start, re.sub(r"\s+", "", group))):
                    return m.group(0)
            if start >= 1 and line[start - 1] == ".":
                # The digits sit right after a dot — which is the shape of BOTH an AMA
                # marker ("…in all cases.35 ILC is…") and a number written without its
                # leading zero, the house style for P values ("P = .35", "P < .001").
                # What separates them is what the dot is attached to.  A sentence-ending
                # dot terminates a word, so a LETTER or a closing bracket/quote comes
                # before it.  A decimal point belongs to a number, and sits either after
                # its integer part ("0.5", "27.1") or after nothing at all when the
                # leading zero is dropped ("P = .35") — and in a table the P value is a
                # cell of its own, ".35" with an empty line to its left, which is why
                # this rule and not the glyph oracle catches it: the oracle anchors on
                # left context, and there is none to anchor on.
                prev = line[start - 2] if start >= 2 else ""
                # "appendix B.4": a section label, a capital letter standing alone.
                if prev.isupper() and (start < 3 or not line[start - 3].isalnum()):
                    return m.group(0)
                if not prev or not (prev.isalpha() or prev in ")]}”’\"'"):
                    # A sentence can END on a number, and then this shape is neither a
                    # decimal nor a P value: "…ISDS cases reached 1,332 in 2023.16 This
                    # ISDS case count…" is a year, a full stop, and a footnote marker.
                    # A law review is full of them — years, articles, dates — and the
                    # text cannot tell that from "P = .35" because the two are spelled
                    # the same.  The glyphs can, so ask before dropping it: in the year
                    # the digits are raised off a flat dot, in the P value they are not.
                    # (The table cell ".35" stays out either way — it has no left
                    # context, so the oracle declines to answer at all.)
                    if not (oracle is not None and _oracle_confirms_superscript(
                            oracle, line, start, re.sub(r"\s+", "", group))):
                        return m.group(0)
            end = m.end(1)
            if re.match(r"\.\d", line[end:end + 2]):
                return m.group(0)
            # Clock-time field ("07:46:51"): a number flanked by a ':' and a
            # digit is an hour/minute/second, not a citation marker.  (The IP in
            # the same download-stamp line, "212.210.15.146", is already caught
            # by the decimal guards above.)
            if start >= 2 and line[start - 1] == ":" and line[start - 2].isdigit():
                return m.group(0)
            if line[end:end + 1] == ":" and line[end + 1:end + 2].isdigit():
                return m.group(0)
            mb = re.search(r"([A-Za-z]+)$", line[:start])
            if mb:
                tok = mb.group(1)
                if len(tok) == 1:
                    return m.group(0)
                if tok.isupper() and len(tok) <= 3:
                    # A short acronym with digits welded on is how a name is spelled —
                    # "BRCA2", "HIV1" — so the digits belong to the word.  But a field
                    # whose vocabulary IS acronyms spells a citation the same way: the
                    # law review's "Cabo Verde-Hungary BIT98" and "Sri Lanka-Singapore
                    # FTA93" are a treaty and its footnote, not an identifier.  The two
                    # are the same string; only the glyphs differ, so let them decide —
                    # in the treaty the digits are raised off a flat "T", in BRCA2 they
                    # are not raised at all.
                    if not (oracle is not None and _oracle_confirms_superscript(
                            oracle, line, start, re.sub(r"\s+", "", group))):
                        return m.group(0)
                if tok.lower() in _SUP_FORMULA_PREFIXES:
                    return m.group(0)
            close = None
            if start >= 1 and line[start - 1] == ")":
                close = start - 1
            elif start >= 2 and line[start - 1] in ",;" and line[start - 2] == ")":
                close = start - 2  # "(n=45),12 withdrew": a count before a word
            if close is not None:
                content = _paren_content_before(line, close)
                if content is not None and re.search(r"[=+*/^±×·−]", content):
                    return m.group(0)
            before = line[max(0, start - 10):start]
            if re.search(rf"\b{_SUP_CONTEXT_WORDS}\.?\s*$", before, re.I):
                return m.group(0)
            norm = re.sub(r"\s+", "", group)
            # Last word to the document itself, which is the only source here that
            # KNOWS rather than infers.  It overrules every guess above — including a
            # "yes" — because the guesses read plain text and it reads the glyphs.
            if oracle is not None and _oracle_denies_superscript(oracle, line, start, norm):
                return m.group(0)
            return f"⟦SUP:{norm}⟧"

        # What a marker may sit behind: a word, or the punctuation that closes one.
        # "?" and "!" end a sentence exactly as "." does — krishnamurthy asks "…to each
        # of the other Member States”?115 Should the only recourse…" — and their absence
        # here was not a judgement that a question takes no footnote, only that nobody
        # had written a question yet.  The guards below are unchanged and still run; this
        # decides which candidates get to be considered at all.
        line = re.sub(
            r"(?<=[A-Za-z.,;:?!)”’\"'%])"
            r"(?![A-Za-z])"
            rf"(\d{{1,3}}(?:\s*[,{_DASH}]\s*\d{{1,3}})*)"
            r"(?!\d)"
            r"(?![A-Za-z])",
            _maybe_sup,
            line,
        )

        # Second pass, and the only one that can ADD a marker: the citation glued to the
        # end of a version number ("CheckM v1.2.2³¹" -> "CheckM v1.2.231").  The rule
        # above requires a marker to follow a letter or a punctuation mark — that rule is
        # what keeps "27.1" and "10-5" out, and it stays — so it cannot even propose
        # these digits, and the veto never sees them.  Only the glyphs can settle it, so
        # only the glyphs are asked, and no glyphs means no marker.
        glued = line
        if oracle is not None:

            def _maybe_glued_sup(m: "re.Match") -> str:
                group = m.group(1)
                start = m.start(1)
                # An exponent is raised after an unraised digit too ("3×10⁶"), so the
                # glyphs alone cannot tell it from a citation.  What tells them apart is
                # the base the digits are attached to: a version or an identifier is a
                # WORD with digits in it, an exponent hangs off a bare quantity.
                #
                # The base is what follows the last operator, not the whole token: in
                # "n=2³" the letter is on the far side of the "=" and belongs to the
                # variable, not to the base — the digits are raised off a plain 2, and
                # that is an exponent.  A hyphen is NOT an operator here: it is how a
                # name is spelled ("SARS-CoV-2³¹", "HIV-1⁴"), and cutting there would
                # throw away a real citation.
                #
                # A base with no letter at all can still be an identifier rather than a
                # quantity, and its second dot says so: "version 4.0.0⁴⁴" is a release,
                # nothing is ever raised to the power of "4.0.0".  A quantity has one
                # dot ("0.5²") or none ("10⁶"), which is what keeps the exponent out.
                token = glued[glued.rfind(" ", 0, start) + 1:m.end(1)]
                base = _MATH_OPERATOR_RE.split(token)[-1]
                if not any(c.isalpha() for c in base) and base.count(".") < 2:
                    # ...unless the base is a date and the apparatus defines the note it
                    # carries, which no exponent can claim, or a bare number standing
                    # alone ("CheckMate 227⁹", "in 2019⁵", "of 0.69¹²"), which the glyphs below
                    # confirm and superscript_exponent still keeps apart from "10⁶".
                    if not (re.fullmatch(r"\d+(?:\.\d+)?", token)
                            or _date_carries_its_note(base, group, notes)):
                        return m.group(0)
                # The version and the marker reach us as ONE run of digits, and the run
                # is read greedily: "FastANI v1.33³⁸" arrives as "…v1.3338", whose first
                # three digits, "338", are no citation number at all — so the marker is
                # never offered to the oracle and the citation is lost in silence.
                # WHERE the raised digits start is precisely what the document knows, so
                # when the whole run does not read as a marker, offer it the shorter
                # suffixes too.  Each is still confirmed glyph by glyph, and the digit in
                # front of it must still be flat, so a wrong split cannot be confirmed.
                for offset in range(len(group)):
                    cand = group[offset:]
                    if not cand[0].isdigit():
                        continue
                    nums = [int(x) for x in re.findall(r"\d{1,3}", cand)]
                    if not nums or any(n < 1 or n > 150 or 1900 <= n <= 2099 for n in nums):
                        continue
                    norm = re.sub(r"\s+", "", cand)
                    if _oracle_confirms_superscript(
                            oracle, glued, start + offset, norm,
                    ) and not superscript_exponent.is_exponent(
                            glued[:start + offset], norm, glued[start + len(group):]):
                        return group[:offset] + f"⟦SUP:{norm}⟧"
                return m.group(0)

            line = re.sub(
                rf"(?<=\d)(\d{{1,3}}(?:\s*[,{_DASH}]\s*\d{{1,3}})*)(?!\d)(?![A-Za-z])",
                _maybe_glued_sup,
                glued,
            )

        converted.append(line)

    body = "\n".join(converted)
    if oracle is not None and _cites_by_superscript(body):
        body = _convert_detached_superscripts(body, oracle)
    return body


# A citation set between brackets, which is the other way a numbered reference can be
# cited: "[12]", "[3, 4]", "[7–9]".
_BRACKET_MARKER_RE = re.compile(rf"\[\s*\d{{1,3}}(?:\s*[,{_DASH}]\s*\d{{1,3}})*\s*\]")


def _cites_by_superscript(body: str) -> bool:
    """Does this document cite by raising the number, or by bracketing it?

    A paper cites one way.  Where the brackets do the citing, a raised digit is a
    FOOTNOTE — "…extremely small gradients⁴" in Attention points at a note explaining
    the dot products, not at reference [4] — and reading it as a citation does not
    merely miss something, it fabricates a citation that the paper never made and hangs
    a claim on it.  Nothing downstream can catch that: the reference counts as cited,
    the coverage looks perfect, and the verdict is passed on a sentence the authors
    never wrote about that source.

    So the detached rule below is offered only to documents that demonstrably cite by
    raising the number: at least a few markers the strict rule already found (one raised
    digit is a footnote; a citation style repeats), and more of them than brackets."""
    raised = body.count("⟦SUP:")
    return raised >= 3 and raised > len(_BRACKET_MARKER_RE.findall(body))


def _convert_detached_superscripts(body: str, oracle) -> str:
    """The marker the typesetter left DETACHED from its word.

    A spaced-out group of raised digits extracts as plain text with the spaces kept::

        …with intensification concentrated in the past decades¹˒²
        ->  …with intensification concentrated in the past decades 1 , 2.

    The strict rule wants the marker directly behind the word it belongs to — that rule
    is what keeps "27.1" and "10-5" out, and it stays — so it proposes nothing here and
    the citation is lost in silence: no orphan is raised, the reference simply comes out
    "never cited", and only the coverage ever says so.

    Nothing in the text can settle this: " 1 , 2" reads exactly like a stray number, and
    a document numbering its lines in the margin puts stray numbers mid-sentence all day
    ("…concentrated 3 in the past decades").  Only the glyphs can, so only they are
    asked — a line number, set flat in the body font, is refused by the same question
    that accepts the marker.

    A footnote's own number is raised too, and a Word-exported PDF prints its notes in
    the middle of the body text.  What tells the two apart is where each sits: the note
    number OPENS a line, a citation marker never does.  The word this rule requires in
    front of the digits is that distinction."""
    out: list[str] = []
    for line in body.split("\n"):

        def _maybe_detached_sup(m: "re.Match", line=line) -> str:
            group = m.group(1)
            start = m.start(1)
            nums = [int(x) for x in re.findall(r"\d{1,3}", group)]
            if not nums or any(n < 1 or 1900 <= n <= 2099 for n in nums):
                return m.group(0)
            if superscript_exponent.is_beyond_a_note(line[:start].rstrip(), nums):
                return m.group(0)
            norm = re.sub(r"\s+", "", group)
            if not _oracle_confirms_superscript(oracle, line, start, norm):
                return m.group(0)
            return f"⟦SUP:{norm}⟧"  # the space goes: the marker belongs to the word

        out.append(re.sub(
            rf"(?<=[A-Za-z)”’\"'])[ \t]+(\d{{1,3}}(?:\s*[,{_DASH}]\s*\d{{1,3}})*)(?!\d)(?![A-Za-z])",
            _maybe_detached_sup,
            line,
        ))
    return "\n".join(out)
