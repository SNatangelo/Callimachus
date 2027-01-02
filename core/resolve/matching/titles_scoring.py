# core/resolve/matching/titles_scoring.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title tokenisation, exact-match, overlap and match-score comparison."""

import re
import unicodedata

try:
    from .. import sources as _sources
    from ..retraction_signals import strip_title_marker
except ImportError:  # direct execution
    from resolve import sources as _sources
    from resolve.retraction_signals import strip_title_marker

from .titles_markup import (
    _comparison_text_with_mathml,
    _comparison_text_with_valid_inline_markup,
    _comparison_text_with_valid_inline_styles,
    _face_markup_token_sequence,
    _has_valid_inline_script,
    _inline_script_signature_tokens,
    _scientific_comparison_tokens,
    _scientific_operator_signature,
)
from .titles_signs import same_signs_spelled_alike
from .titles_tex import detex_inline_math


TITLE_MISMATCH_MAX = 0.20     # below this: hard identifier mismatch


TITLE_WARN_MAX = 0.50         # between MISMATCH and WARN: yellow warning "check the DOI"


TITLE_MIN_TOKENS = 4          # titles too short: check skipped (too noisy)


def without_retraction_marker(title: str | None) -> str | None:
    """The title without a publisher's retraction marker, for comparison only.

    The marker is the publisher's stamp on the record, not part of the work's
    title, so it must not count against the match. The shared rule decides what
    a marker is; a title without one is returned unchanged. Nothing here reads
    or sets a retraction flag.
    """
    if not isinstance(title, str):
        return title
    stripped = strip_title_marker(title)
    return title if stripped is None else stripped


def _title_pair_tokens(left: str | None, right: str | None) -> tuple[set, set]:
    """Tokenize title pairs while preserving valid scientific markup semantics."""
    left_text, left_mathml = _comparison_text_with_mathml(left)
    right_text, right_mathml = _comparison_text_with_mathml(right)
    left_text, _ = _comparison_text_with_valid_inline_styles(left_text)
    right_text, _ = _comparison_text_with_valid_inline_styles(right_text)
    left_face_tokens, left_face = _face_markup_token_sequence(
        left_text, include_script=False, drop_stopwords=True,
    )
    right_face_tokens, right_face = _face_markup_token_sequence(
        right_text, include_script=False, drop_stopwords=True,
    )
    if left_face or right_face:
        if (
            left_face and right_face
            and _has_valid_inline_script(left_text)
            and _has_valid_inline_script(right_text)
        ):
            left_face_tokens, _ = _face_markup_token_sequence(
                left_text, include_script=True, drop_stopwords=True,
            )
            right_face_tokens, _ = _face_markup_token_sequence(
                right_text, include_script=True, drop_stopwords=True,
            )
        return set(left_face_tokens), set(right_face_tokens)
    if left_mathml or right_mathml:
        # MathML may serialize a subscript/superscript as ``U`` and ``235``
        # while citations write the same identifier as ``U235``. Split both
        # sides at letter/digit boundaries only in this MathML comparison.
        return (
            set(_scientific_comparison_tokens(left_text, drop_stopwords=True)),
            set(_scientific_comparison_tokens(right_text, drop_stopwords=True)),
        )
    return _sources._tokens(left_text), _sources._tokens(right_text)


def _titles_exactly_match(
    left: str | None, right: str | None, *, allow_joined: bool = True,
) -> bool:
    left = detex_inline_math(left)
    right = detex_inline_math(right)
    left_text, left_mathml = _comparison_text_with_mathml(left)
    right_text, right_mathml = _comparison_text_with_mathml(right)
    left_text, _ = _comparison_text_with_valid_inline_styles(left_text)
    right_text, _ = _comparison_text_with_valid_inline_styles(right_text)
    left_face_tokens, left_face = _face_markup_token_sequence(
        left_text, include_script=False, drop_stopwords=False,
    )
    right_face_tokens, right_face = _face_markup_token_sequence(
        right_text, include_script=False, drop_stopwords=False,
    )
    if left_face or right_face:
        if (
            left_face and right_face
            and _has_valid_inline_script(left_text)
            and _has_valid_inline_script(right_text)
        ):
            left_face_tokens, _ = _face_markup_token_sequence(
                left_text, include_script=True, drop_stopwords=False,
            )
            right_face_tokens, _ = _face_markup_token_sequence(
                right_text, include_script=True, drop_stopwords=False,
            )
        return left_face_tokens == right_face_tokens
    if left_mathml or right_mathml or _has_literal_symbols(left_text, right_text):
        return _scientific_comparison_tokens(
            left_text, drop_stopwords=False,
        ) == _scientific_comparison_tokens(right_text, drop_stopwords=False)
    left_key = _title_key(left_text)
    right_key = _title_key(right_text)
    return bool(left_key and right_key and (
        left_key == right_key
        or (allow_joined and left_key.replace(" ", "") == right_key.replace(" ", ""))
    ))


def _has_literal_symbols(left: str, right: str) -> bool:
    for text in (left, right):
        for index, char in enumerate(text):
            category = unicodedata.category(char)
            if category.startswith("S") and char not in "<>":
                return True
            if category.startswith("L") and ord(char) > 127:
                return True
            if char == "-" and index > 0 and text[index - 1].isdigit():
                return True
    return False


def _comparison_needs_direct_score(
    left: str | None, right: str | None, left_text: str, right_text: str,
) -> bool:
    """Use decoded title representations directly when markup changed visibility."""
    return (
        _has_literal_symbols(left_text, right_text)
        or left_text != str(left or "")
        or right_text != str(right or "")
    )


_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4,
    "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
    "ninth": 9, "tenth": 10,
}


def _title_ordinals(text: str | None) -> set[int]:
    values = set()
    for token in re.findall(r"[a-z]+|\d+", str(text or "").lower()):
        if token in _ORDINALS:
            values.add(_ORDINALS[token])
        elif token.isdigit() and 1 <= int(token) <= 10:
            values.add(int(token))
    return values

# Longest run of adjacent pieces a rejoin will try to weld back into one word.


_REJOIN_MAX_PIECES = 4


_ALPHA_PIECES_RE = re.compile(r"[a-zà-ÿ]+")


def _rejoined_tokens(raw_entry: str) -> set[str]:
    """Words recoverable by welding back together pieces a broken text layer split.

    A PDF whose text layer carries word-internal spaces spells its bibliography in
    pieces — "coho rt Oto mo rpha" for "cohort Otomorpha" — and the tokenizer keeps
    whichever pieces reach three characters, so the entry ends up full of fragments
    that match nothing.  Welding adjacent pieces recovers the real words.

    Only runs containing a piece too short to be a word on its own are welded: an
    intact "internal fertilization" is never joined into "internalfertilization".
    The welds are then compared by token EQUALITY like everything else, so a weld
    that happens to be nonsense simply matches nothing.  That last point is what
    keeps this safe, and it is easy to lose: comparing a de-spaced entry by
    SUBSTRING instead rescues a genuinely wrong DOI, because "leaders" sits inside
    "leadership".  A test pins the difference.
    """
    pieces = _ALPHA_PIECES_RE.findall(_sources._norm(raw_entry))
    welded: set[str] = set()
    for start in range(len(pieces)):
        for size in range(2, _REJOIN_MAX_PIECES + 1):
            run = pieces[start:start + size]
            if len(run) < size:
                break
            if all(len(piece) >= 3 for piece in run):
                continue
            word = "".join(run)
            # Filtered through _tokens rather than against the stop list directly,
            # so a weld is kept on exactly the terms the comparison would count.
            if len(word) >= 4 and _sources._tokens(word):
                welded.add(word)
    return welded


# British and American spellings of one word: haemoglobin, oedema, tumour,
# randomised, analyse, centre, modelling.
_SPELLINGS = tuple((re.compile(pattern), fold) for pattern, fold in (
    (r"ae|oe", "e"), (r"(?<=[a-z]{3})our(?!$)|(?<=[a-z]{2})our$", "or"),
    (r"(?<=[a-z]{3})is(?=e[ds]?$|ing$|ation|er)", "iz"), (r"(?<=[a-z])lys(?=e[ds]?$|ing$)", "lyz"),
    (r"(fib|cent|theat|goit|spect|met|lit|tit)re(?=s?$)", r"\1er"),
    (r"(?<=[a-z]{3}[aeiou])ll(?=ed$|ing$|er$)", "l"),
))


def _one_spelling(token: str) -> str:
    for pattern, fold in _SPELLINGS:
        token = pattern.sub(fold, token)
    return token


def title_overlap(matched_title: str | None, raw_entry: str | None) -> float | None:
    """Fraction of distinctive tokens in the service-returned title that appear in the
    cited entry. None if not computable (title absent or too short)."""
    matched_title = without_retraction_marker(matched_title)
    if not matched_title or not raw_entry:
        return None
    title_tokens, entry_tokens = _title_pair_tokens(matched_title, raw_entry)
    if len(title_tokens) < TITLE_MIN_TOKENS:
        # Short titles are ambiguous in a token-set comparison.  They only
        # match when the complete normalized strings are identical.
        if not _titles_exactly_match(matched_title, raw_entry, allow_joined=False):
            return None
        return 1.0
    if not entry_tokens:
        return None
    overlap = len(title_tokens & entry_tokens) / len(title_tokens)
    if overlap < TITLE_MISMATCH_MAX:
        # About to read as a different work.  Before saying so, ask whether the
        # entry could be read at all: an unreadable citation is not evidence
        # against the identifier its author supplied.  Welding the entry's
        # fragments can only ADD tokens, so this can rescue a comparison and never
        # damage one — and it is attempted nowhere else, so an entry that was not
        # about to be called a mismatch is untouched.
        repaired = title_tokens & (entry_tokens | _rejoined_tokens(raw_entry))
        overlap = max(overlap, len(repaired) / len(title_tokens))
    if overlap < TITLE_WARN_MAX:
        # Nor is a word spelled the British or the American way a different word.
        # Both sides are folded alike, so this too can only add matches.
        entry_spellings = {_one_spelling(token) for token in entry_tokens}
        spelled = sum(_one_spelling(token) in entry_spellings for token in title_tokens)
        overlap = max(overlap, spelled / len(title_tokens))
    return round(overlap, 3)


# An unspaced en dash is a hyphen ("short\u2013term"); spaced, it sets a subtitle off.
_SUBTITLE_DELIMITER_RE = re.compile(r"[:.?!\u2014(\[]|\s[-\u2013]\s")

# Substantive words a cited main title may add to a record before it names a
# different, more specific work than the record.
_EXTENSION_MIN_EXTRA_TOKENS = 2


def cited_title_extends_record(
    cited_title: str | None, record_title: str | None,
) -> bool:
    """Whether the cited main title is the record title plus substantive extra words.

    ``title_overlap`` only asks how much of the RECORD is found in the citation, so
    "Long short-term memory networks for clinical time series" reads as a perfect
    match for the record "Long Short-Term Memory".  A subtitle, annotation or
    leading article is not an extension: only the text before the first subtitle
    delimiter is compared, and stopwords never count as extra words.  Records under
    ``TITLE_MIN_TOKENS`` distinctive tokens are never judged here.
    """
    if not cited_title or not record_title:
        return False
    main_segment = _SUBTITLE_DELIMITER_RE.split(str(cited_title), maxsplit=1)[0]
    main_tokens, record_tokens = _title_pair_tokens(main_segment, record_title)
    if len(record_tokens) < TITLE_MIN_TOKENS or not record_tokens <= main_tokens:
        return False
    return len(main_tokens - record_tokens) >= _EXTENSION_MIN_EXTRA_TOKENS


def title_flag(overlap: float | None) -> str | None:
    """None=ok | 'warn'=check manually | 'mismatch'=different work."""
    if overlap is None:
        return None
    if overlap < TITLE_MISMATCH_MAX:
        return "mismatch"
    if overlap < TITLE_WARN_MAX:
        return "warn"
    return None


_MATHSCRIPT_UNICODE_LETTERS = {
    "\U0001d49c": "A",
    "\u212c": "B",
    "\U0001d49e": "C",
    "\U0001d49f": "D",
    "\u2130": "E",
    "\u2131": "F",
    "\U0001d4a2": "G",
    "\u210b": "H",
    "\u2110": "I",
    "\U0001d4a5": "J",
    "\U0001d4a6": "K",
    "\u2112": "L",
    "\u2133": "M",
    "\U0001d4a9": "N",
    "\U0001d4aa": "O",
    "\U0001d4ab": "P",
    "\U0001d4ac": "Q",
    "\u211b": "R",
    "\U0001d4ae": "S",
    "\U0001d4af": "T",
    "\U0001d4b0": "U",
    "\U0001d4b1": "V",
    "\U0001d4b2": "W",
    "\U0001d4b3": "X",
    "\U0001d4b4": "Y",
    "\U0001d4b5": "Z",
    "\U0001d4b6": "a",
    "\U0001d4b7": "b",
    "\U0001d4b8": "c",
    "\U0001d4b9": "d",
    "\u212f": "e",
    "\U0001d4bb": "f",
    "\u210a": "g",
    "\U0001d4bd": "h",
    "\U0001d4be": "i",
    "\U0001d4bf": "j",
    "\U0001d4c0": "k",
    "\U0001d4c1": "l",
    "\U0001d4c2": "m",
    "\U0001d4c3": "n",
    "\u2134": "o",
    "\U0001d4c5": "p",
    "\U0001d4c6": "q",
    "\U0001d4c7": "r",
    "\U0001d4c8": "s",
    "\U0001d4c9": "t",
    "\U0001d4ca": "u",
    "\U0001d4cb": "v",
    "\U0001d4cc": "w",
    "\U0001d4cd": "x",
    "\U0001d4ce": "y",
    "\U0001d4cf": "z",
}


_MATHSCRIPT_TEX_SINGLE_LETTER_RE = re.compile(
    r"(?<!\$)\$(?!\$)\\mathscr\{([A-Za-z])\}\$(?!\$)"
)


def _same_script_math_title_serialization(left: str, right: str) -> bool:
    """Match only exact title text with a paired TeX/Unicode script-letter atom."""
    signatures: list[list[tuple[str, str]]] = []
    atom_kinds_by_title: list[list[str]] = []

    for text in (left, right):
        signature: list[tuple[str, str]] = []
        atom_kinds: list[str] = []
        literal: list[str] = []
        index = 0

        while index < len(text):
            tex_atom = _MATHSCRIPT_TEX_SINGLE_LETTER_RE.match(text, index)
            if tex_atom is not None:
                if literal:
                    signature.append(("text", "".join(literal)))
                    literal.clear()
                signature.append(("script", tex_atom.group(1)))
                atom_kinds.append("tex")
                index = tex_atom.end()
                continue

            character = text[index]
            if character in "$\\<>":
                return False
            if character == "&" and re.match(
                r"&(?:[A-Za-z]+|#(?:[0-9]+|[xX][0-9A-Fa-f]+));",
                text[index:],
            ):
                return False

            script_letter = _MATHSCRIPT_UNICODE_LETTERS.get(character)
            if script_letter is None:
                literal.append(character)
            else:
                if literal:
                    signature.append(("text", "".join(literal)))
                    literal.clear()
                signature.append(("script", script_letter))
                atom_kinds.append("unicode")
            index += 1

        if literal:
            signature.append(("text", "".join(literal)))
        if not atom_kinds:
            return False
        signatures.append(signature)
        atom_kinds_by_title.append(atom_kinds)

    if signatures[0] != signatures[1]:
        return False
    return any(
        (left_kind, right_kind) in {("tex", "unicode"), ("unicode", "tex")}
        for left_kind, right_kind in zip(
            atom_kinds_by_title[0], atom_kinds_by_title[1],
        )
    )


def _title_match_score(cited_title: str | None, matched_title: str | None) -> float | None:
    """Score a title comparison, making very short titles exact-match only.

    A publisher's retraction marker is removed from both titles first, so the
    comparison is between the work titles alone.
    """
    cited_title = without_retraction_marker(cited_title)
    matched_title = without_retraction_marker(matched_title)
    if not cited_title or not matched_title:
        return None
    if _same_script_math_title_serialization(cited_title, matched_title):
        return 1.0
    # Providers (arXiv, DataCite) serve the TeX source, and BibTeX citations may
    # keep it too: compare both sides in the typeset form.
    cited_title = detex_inline_math(cited_title)
    matched_title = detex_inline_math(matched_title)
    cited_tokens, matched_tokens = _title_pair_tokens(cited_title, matched_title)
    cited_text, cited_mathml = _comparison_text_with_mathml(cited_title)
    matched_text, matched_mathml = _comparison_text_with_mathml(matched_title)
    cited_score_text, matched_score_text = cited_text, matched_text
    cited_text, _ = _comparison_text_with_valid_inline_styles(cited_text)
    matched_text, _ = _comparison_text_with_valid_inline_styles(matched_text)
    _, cited_face = _face_markup_token_sequence(
        cited_text, include_script=False, drop_stopwords=True,
    )
    _, matched_face = _face_markup_token_sequence(
        matched_text, include_script=False, drop_stopwords=True,
    )
    if (
        cited_face or matched_face or cited_mathml or matched_mathml
        or _has_literal_symbols(cited_text, matched_text)
    ) and (
        _scientific_operator_signature(cited_title, matched_title)
        != _scientific_operator_signature(matched_title, cited_title)
    ):
        alike = same_signs_spelled_alike(cited_title, matched_title)
        return _title_match_score(*alike) if alike else 0.0
    if cited_face or matched_face:
        if not cited_tokens or not matched_tokens:
            return None
        if len(cited_tokens) < TITLE_MIN_TOKENS:
            return 1.0 if _titles_exactly_match(cited_title, matched_title) else 0.0
        return round(len(cited_tokens & matched_tokens) / len(matched_tokens), 3)
    if (
        _comparison_needs_direct_score(
            cited_title, matched_title, cited_score_text, matched_score_text,
        )
        and not (cited_face or matched_face)
    ):
        cited_symbol_tokens = set(_scientific_comparison_tokens(cited_text, drop_stopwords=True))
        matched_symbol_tokens = set(_scientific_comparison_tokens(matched_text, drop_stopwords=True))
        if not cited_symbol_tokens or not matched_symbol_tokens:
            return None
        if len(cited_symbol_tokens) < TITLE_MIN_TOKENS:
            return 1.0 if _titles_exactly_match(cited_title, matched_title) else 0.0
        return round(len(cited_symbol_tokens & matched_symbol_tokens) / len(matched_symbol_tokens), 3)
    if len(cited_tokens) < TITLE_MIN_TOKENS:
        if (
            cited_mathml or matched_mathml or cited_face or matched_face
            or _comparison_needs_direct_score(
                cited_title, matched_title, cited_score_text, matched_score_text,
            )
        ):
            if not cited_tokens or not matched_tokens:
                return None
            return 1.0 if _titles_exactly_match(cited_title, matched_title) else 0.0
        cited_key = _title_key(cited_text)
        matched_key = _title_key(matched_text)
        if not cited_key or not matched_key:
            return None
        return 1.0 if cited_key == matched_key else 0.0
    return title_overlap(matched_text, cited_text)


def _title_key(text: str | None) -> str:
    # Use the same conservative PDF-artifact normalization as token matching.
    # Otherwise a short title split as ``de-\npression`` takes the exact-match
    # branch and is treated as a different work even when every other identity
    # field agrees.
    return " ".join(re.findall(r"[a-z0-9]+", _sources._norm(str(text or ""))))


def _same_work_title_match(left: str | None, right: str | None) -> bool:
    left_key = _title_key(left)
    right_key = _title_key(right)
    if not left_key or not right_key:
        return False
    if left_key == right_key:
        return True
    overlap = title_overlap(left, right)
    return overlap is not None and overlap >= 0.85


def _title_key_contains(container: str | None, contained: str | None) -> bool:
    container_key = _title_key(container)
    contained_key = _title_key(contained)
    if not container_key or not contained_key:
        return False
    return contained_key in container_key


def colon_suffix_title_match(cited_title: str | None, article_title: str | None) -> bool:
    """Whether a citation's post-colon suffix exactly names the article title.

    Series-title citations (``Series title: Article title``) are common in
    medical guidance.  This is intentionally *only* a title-shape predicate:
    callers must pair it with an exact identifier or author+year evidence before
    treating it as identity confirmation.
    """
    cited = str(cited_title or "")
    if ":" not in cited:
        return False
    suffix = cited.rsplit(":", 1)[1]
    suffix_tokens = set(re.findall(r"[a-z0-9]+", suffix.lower()))
    article_tokens = set(re.findall(r"[a-z0-9]+", str(article_title or "").lower()))
    return bool(
        len(suffix_tokens) >= 3
        and _title_key(suffix) == _title_key(article_title)
    )


def _abbreviated_title_tokens(text: str | None) -> set[str]:
    """Lightly normalize title tokens for abbreviated-title detection.

    This keeps the guard conservative while smoothing simple word-form
    differences such as singular/plural variants ("network" vs "networks").
    """
    tokens = _sources._tokens(text or "")
    normalized = set()
    for token in tokens:
        tok = str(token or "").strip().lower()
        if not tok:
            continue
        if len(tok) > 4 and tok.endswith("ies"):
            tok = tok[:-3] + "y"
        elif len(tok) > 4 and tok.endswith("es"):
            tok = tok[:-2]
        elif len(tok) > 3 and tok.endswith("s"):
            tok = tok[:-1]
        normalized.add(tok)
    return normalized


def _raw_title_proof_tokens(
    text: str | None, *, include_face_script: bool = False,
) -> tuple[list[str | tuple[object, ...]], bool]:
    """Tokenize only the literal-title proof, retaining Unicode and operators."""
    mathml_text, _ = _comparison_text_with_mathml(text)
    normalized = _sources._norm(mathml_text)
    visible_text, _ = _comparison_text_with_valid_inline_markup(normalized)
    tokens: list[str | tuple[object, ...]] = _scientific_comparison_tokens(
        visible_text, drop_stopwords=False,
    )
    script_signatures = _inline_script_signature_tokens(
        normalized, drop_stopwords=False,
    )
    if include_face_script:
        tokens.extend(script_signatures)
    return tokens, bool(script_signatures)


def _raw_title_proof_pair_tokens(
    left: str | None, right: str | None,
) -> tuple[list[str | tuple[str, str]], list[str | tuple[str, str]]]:
    left_tokens, left_face_markup = _raw_title_proof_tokens(left)
    right_tokens, right_face_markup = _raw_title_proof_tokens(right)
    if left_face_markup and right_face_markup:
        left_tokens, _ = _raw_title_proof_tokens(left, include_face_script=True)
        right_tokens, _ = _raw_title_proof_tokens(right, include_face_script=True)
    return left_tokens, right_tokens
