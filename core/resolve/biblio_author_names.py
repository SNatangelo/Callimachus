#!/usr/bin/env python3
# core/resolve/biblio_author_names.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author name equivalence rules for bibliographic reconciliation."""

from __future__ import annotations

from .matching.authors import (_fold_author)
from .matching.authors import _FAMILY_PARTICLES, _NAME_SUFFIXES, _expand_german_umlauts
import re
from .biblio_values import (_normalized_author_text, _string_value)
from .word_lists import record_list

# One or two romanised syllables: a given name that only adds these to another
# ("Wei" / "Weiwei", "Jun" / "Junjie", "Ken" / "Kenji") is a different compound
# name, not a short form ("Josh" / "Joshua" adds "ua", no standalone syllable).
_SYLLABLE = (
    r"(?:(?:zh|ch|sh|[bpmfdtnlgkhjqxrzcsyw])"
    r"(?:iang|iong|uang|ang|eng|ing|ong|iao|ian|uai|uan|ai|ei|ao|ou|an|en|in|un"
    r"|ia|ie|iu|ua|uo|ui|a|o|e|i|u|v)"
    r"|ang|eng|ai|ei|ao|ou|an|en|er|a|o|e)"
)
_COMPOUND_EXTENSION = re.compile(rf"{_SYLLABLE}{{1,2}}", re.IGNORECASE)
# The initials closing a surname-first name: "JA", "J-W".
_INITIALS_BLOCK = re.compile(r"[A-Z](?:-?[A-Z]){0,2}")


def _author_name_fields(
    value: object,
) -> tuple[str, str | None, str | None, str | None] | None:
    if isinstance(value, dict):
        name = _string_value(value.get("name"))
        given = _string_value(value.get("given"))
        family = _string_value(value.get("family"))
        particle = _string_value(value.get("particle"))
        if name is None:
            name = " ".join(
                part for part in (
                    given, particle, family, _string_value(value.get("suffix")),
                ) if part
            ) or None
        if name is None:
            return None
        return name, family, given, particle
    name = _string_value(value)
    return (name, None, None, None) if name is not None else None


def _author_name_parts(
    name: str,
    *,
    family: str | None = None,
    given: str | None = None,
    particle: str | None = None,
    known_family: str | None = None,
) -> tuple[str, tuple[str, ...]] | None:
    if not name.strip():
        return None
    if family is not None:
        family_text = " ".join(part for part in (particle, family) if part)
        family_key = _normalized_author_text(family_text)
        if family_key is None:
            return None
        if given is not None:
            given_key = _normalized_author_text(given)
            if given_key is None:
                return None
            return family_key, tuple(given_key.split())
        if "," in name:
            _record_family, record_given = name.split(",", maxsplit=1)
            given_key = _normalized_author_text(record_given)
            if given_key is None:
                return None
            return family_key, tuple(given_key.split())
        name_key = _normalized_author_text(name)
        if name_key is None:
            return None
        name_tokens = name_key.split()
        family_tokens = family_key.split()
        if name_tokens[-len(family_tokens):] == family_tokens:
            return family_key, tuple(name_tokens[:-len(family_tokens)])
        return family_key, ()
    if "," in name:
        family, given = name.split(",", maxsplit=1)
        family_key = _normalized_author_text(family)
        given_key = _normalized_author_text(given)
        if family_key is None or given_key is None:
            return None
        return family_key, tuple(given_key.split())
    name_key = _normalized_author_text(name)
    if name_key is None:
        return None
    tokens = name_key.split()
    if not tokens:
        return None
    if known_family is not None:
        family_key = _normalized_author_text(known_family)
        if family_key is None:
            return None
        family_tokens = family_key.split()
        if tokens[-len(family_tokens):] == family_tokens:
            return family_key, tuple(tokens[:-len(family_tokens)])
        if len(family_tokens) > 1 and tokens[-1] == family_tokens[-1]:
            return None
    family_key = tokens[-1]
    given_tokens = tuple(tokens[:-1])
    return family_key, given_tokens


def _matches_with_middle_initial_omitted(
    short: tuple[str, ...], long: tuple[str, ...],
    fields: tuple[str, str | None, str | None, str | None],
) -> bool:
    name, _family, given, _particle = fields
    if len(long) != len(short) + 1 or len("".join(short)) < 2 or short[0] != long[0] or name.count(",") > 1:
        return False
    given_text = given or (name.partition(",")[2] if "," in name else name)
    raw_tokens = [token for token in given_text.split(" ") if _fold_author(token)][:len(long)]
    if tuple(_fold_author(token) for token in raw_tokens) != long:
        return False
    return any(
        re.fullmatch(r"[A-Za-z]\.?", token) and long[:index] + long[index + 1:] == short
        for index, token in enumerate(raw_tokens[1:], 1)
    )


def _ambiguous_surname_initial_order(plain: object, structured: object) -> bool:
    if not isinstance(plain, str) or not isinstance(structured, dict):
        return False
    if (
        "," in plain or structured.get("literal") or structured.get("suffix")
        or structured.get("role") or structured.get("roles")
        or structured.get("_has_explicit_role")
    ):
        return False

    given = _string_value(structured.get("given"))
    family = _string_value(structured.get("family"))
    if given is None or family is None:
        return False
    given_tokens = given.split()
    if not given_tokens or not all(
        re.fullmatch(r"[A-Za-z]\.?", token) for token in given_tokens
    ):
        return False

    family_text = " ".join(
        part for part in (_string_value(structured.get("particle")), family) if part
    )
    family_key = _normalized_author_text(family_text)
    if family_key is None:
        return False
    family_tokens = family_key.split()
    if not family_tokens or not any(len(token) > 1 for token in family_tokens):
        return False

    plain_tokens = plain.split()
    if len(plain_tokens) != len(family_tokens) + len(given_tokens):
        return False
    plain_initials = plain_tokens[-len(given_tokens):]
    if not all(re.fullmatch(r"[A-Za-z]\.?", token) for token in plain_initials):
        return False
    if tuple(token.rstrip(".").casefold() for token in plain_initials) != tuple(
        token.rstrip(".").casefold() for token in given_tokens
    ):
        return False
    plain_family = " ".join(plain_tokens[:-len(given_tokens)])
    return _normalized_author_text(plain_family) == family_key


def _surname_initials_reading(plain: object, structured: object) -> dict[str, str] | None:
    """Read a Vancouver/NLM byline name ("Topol EJ") against a structured record name.

    The undotted block of 1-3 capitals can only be initials once the preceding
    tokens equal the record's family and the record carries at least one full
    given name, or only initials that the joined block repeats ("Fisher RA" /
    "R. A.") or that begin alike ("Jones A" / "A. S."). One initial against one
    keeps the deliberate uncertainty of ``_ambiguous_surname_initial_order``.
    """
    if not isinstance(plain, str) or not isinstance(structured, dict) or "," in plain:
        return None
    if (
        structured.get("literal") or structured.get("suffix")
        or structured.get("role") or structured.get("roles")
        or structured.get("_has_explicit_role")
    ):
        return None
    given = _string_value(structured.get("given"))
    family = _string_value(structured.get("family"))
    tokens = plain.split()
    if given is None or family is None or len(tokens) < 2:
        return None
    if not _INITIALS_BLOCK.fullmatch(tokens[-1]):
        return None
    initials = tokens[-1].replace("-", "")
    given_tokens = [_fold_author(token) for token in given.split()]
    if not any(len(token) > 1 for token in given_tokens):
        short, long = sorted((initials.casefold(), "".join(given_tokens)), key=len)
        if len(long) < 2 or not short or not long.startswith(short):
            return None
    particle = _string_value(structured.get("particle"))
    cited_key = _normalized_author_text(" ".join(tokens[:-1]))
    if cited_key != _normalized_author_text(" ".join(part for part in (particle, family) if part)):
        # "Amina A." + "M Iqbal": the registry left a middle initial on the surname.
        family = re.sub(r"^(?:[A-Z]\.? )+(?=[^\W\d_]{2})", "", family)
        if cited_key != _normalized_author_text(" ".join(part for part in (particle, family) if part)):
            return None
    if cited_key is None:
        return None
    reading = {"family": family, "given": " ".join(initials)}
    if particle:
        reading["particle"] = particle
    return reading


def _surname_initials_against_full_name(plain: object, full: object) -> dict[str, str] | None:
    """Read "Zeng Y" against a name printed whole, given name first ("Yi Zeng").

    OpenAlex states the name as one text. The undotted capitals are initials only
    when the words before them, more than a letter, are exactly the last words of the
    whole name. Whether they fit the given names is compared afterwards.
    """
    if isinstance(full, dict) and not any(full.get(key) for key in (
        "given", "family", "particle", "suffix", "role", "roles", "_has_explicit_role",
    )):
        full = full.get("name")
    if not isinstance(plain, str) or not isinstance(full, str) or "," in plain or "," in full:
        return None
    tokens = plain.split()
    if len(tokens) < 2 or not _INITIALS_BLOCK.fullmatch(tokens[-1]):
        return None
    family = " ".join(tokens[:-1])
    family_words = (_normalized_author_text(family) or "").split()
    full_words = (_normalized_author_text(full) or "").split()
    if (
        len(full_words) <= len(family_words) or full_words[-len(family_words):] != family_words
        or not any(len(word) > 1 for word in family_words)
    ):
        return None
    return {"family": family, "given": " ".join(tokens[-1].replace("-", ""))}


def _same_words_split_differently(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    """Whether two names read in order (given names, then family) are the same words.

    An initial stands for its word, and the longer name may hold extra middle
    initials ("Gabriel J. Garcia Marquez" / "Gabriel Garcia Marquez"). Order
    matters: "Li Wang" is not "Wang Li".
    """
    short, long = sorted((left, right), key=len)
    if not short or not _same_word(short[0], long[0]):
        return False
    position = 1
    for token in short[1:]:
        while position < len(long) and not _same_word(token, long[position]):
            if len(long[position]) > 1:
                return False  # only a middle initial may be left out
            position += 1
        if position == len(long):
            return False
        position += 1
    return all(len(token) == 1 for token in long[position:])


def _same_word(left: str, right: str) -> bool:
    return left == right or (len(left) == 1 and right.startswith(left)) or (
        len(right) == 1 and left.startswith(right)
    )


def _states_family_boundary(value: object) -> bool:
    """Whether a name says where its given names end and its family begins."""
    if isinstance(value, dict):
        return bool(_string_value(value.get("given")) and _string_value(value.get("family")))
    return isinstance(value, str) and "," in value


def _boundary_offsets(tokens: tuple[str, ...]) -> set[int]:
    offsets, total = set(), 0
    for token in tokens[:-1]:
        total += len(token)
        offsets.add(total)
    return offsets


def _differing_family_spelling(
    left_tokens: tuple[str, ...], right_tokens: tuple[str, ...], shorter_family: list[str],
) -> bool | None:
    """Judge two fully spelled names (given then family tokens) whose family keys differ.

    The same letters split at fewer word boundaries ("Richard Webster" /
    "RichardWebster", "Sanchez-Fernandez") are the same name. One extra
    trailing surname ("Carlos Riquelme Ruiz" / "Carlos Riquelme") stays
    undetermined, unless the family both share is only a particle ("Le" /
    "Le Roux"), which is no shared surname. Anything else differs on this
    folded reading, the same words with the family starting elsewhere too
    ("North, Ada Marie" / given "Ada", family "Marie North"): nothing was
    joined, two explicit boundaries disagree. The public
    ``_author_name_equivalent`` may still recognize a spelling variant.
    """
    if left_tokens == right_tokens:
        return False
    if "".join(left_tokens) == "".join(right_tokens):
        left_cuts, right_cuts = _boundary_offsets(left_tokens), _boundary_offsets(right_tokens)
        return left_cuts <= right_cuts or right_cuts <= left_cuts
    short, long = sorted((left_tokens, right_tokens), key=len)
    if (
        len(long) == len(short) + 1 and long[:-1] == short
        and any(word not in _FAMILY_PARTICLES for word in shorter_family)
    ):
        return None
    return False


def _author_name_spelling_equivalent(
    left: object, right: object, *, allow_omitted_middle_initial: bool = True,
) -> bool | None:
    """Compare two names on their spelling (folded case, accents and separators).

    A surname-initials form ("Smith JA") is first rewritten as "Smith, J. A."
    and compared again through the public ``_author_name_equivalent``, so its
    spelling-variant readings apply to that form too.
    """
    left_reading = _surname_initials_reading(left, right) or _surname_initials_against_full_name(left, right)
    if left_reading is not None:
        return _author_name_equivalent(
            left_reading, right, allow_omitted_middle_initial=allow_omitted_middle_initial,
        )
    right_reading = _surname_initials_reading(right, left) or _surname_initials_against_full_name(right, left)
    if right_reading is not None:
        return _author_name_equivalent(
            left, right_reading, allow_omitted_middle_initial=allow_omitted_middle_initial,
        )
    left_fields, right_fields = _author_name_fields(left), _author_name_fields(right)
    if left_fields is None or right_fields is None:
        return None
    left_name, left_family, left_given, left_particle = left_fields
    right_name, right_family, right_given, right_particle = right_fields
    left_parts = _author_name_parts(
        left_name,
        family=left_family,
        given=left_given,
        particle=left_particle,
        known_family=(
            " ".join(part for part in (right_particle, right_family) if part)
            if left_family is None and right_family is not None else None
        ),
    )
    right_parts = _author_name_parts(
        right_name,
        family=right_family,
        given=right_given,
        particle=right_particle,
        known_family=(
            " ".join(part for part in (left_particle, left_family) if part)
            if right_family is None and left_family is not None else None
        ),
    )
    if left_parts is None or right_parts is None:
        return None
    left_family, left_given = left_parts
    right_family, right_given = right_parts
    if (
        left_family != right_family
        and len(left_family.split()) == len(right_family.split()) == 1
        and len(left_given) == len(right_given) == 1
        and len(left_given[0]) > 1
        and len(right_given[0]) > 1
        and left_family == right_given[0]
        and right_family == left_given[0]
        and not any(
            isinstance(item, dict) and item.get("suffix") for item in (left, right)
        )
    ):
        return None
    if (
        _ambiguous_surname_initial_order(left, right)
        or _ambiguous_surname_initial_order(right, left)
    ):
        return None
    if left_family != right_family:
        # A byline ending in a dotted initial that repeats the other name's
        # given names ("Ed H." / "Ed H. Chi") has lost its family name.
        if any(
            fields[1] is None and "," not in fields[0]
            and re.fullmatch(r"[^\W\d_]\.", fields[0].split()[-1])
            and (*given, *family.split()) == other_given
            for fields, family, given, other_given in (
                (left_fields, left_family, left_given, right_given),
                (right_fields, right_family, right_given, left_given),
            )
        ):
            return None
        if (
            left_given and right_given
            and not any(isinstance(item, dict) and item.get("suffix") for item in (left, right))
        ):
            left_tokens = (*left_given, *left_family.split())
            right_tokens = (*right_given, *right_family.split())
            if (
                _states_family_boundary(left) and _states_family_boundary(right)
                and "".join(left_given) != "".join(right_given)
            ):
                # Both cut given from family, at different places. The same
                # words cut elsewhere ("Garcia Marquez, Gabriel" against given
                # "Gabriel Garcia", family "Marquez"; "North, Ada Marie" against
                # family "Marie North") may be one compound surname: undetermined.
                # Different words are two people.
                return None if _same_words_split_differently(left_tokens, right_tokens) else False
            if all(len(token) > 1 for token in (*left_tokens, *right_tokens)):
                return _differing_family_spelling(
                    left_tokens, right_tokens,
                    min(left_family.split(), right_family.split(), key=len),
                )
        return False
    if not left_given or not right_given:
        return True if not left_given and not right_given else None
    # A compound given name written with or without its inner space
    # ("Mohammad Taghi" / "MohammadTaghi") is the same name; initials never join.
    if (
        len(left_given) != len(right_given)
        and all(len(token) > 1 for token in (*left_given, *right_given))
        and "".join(left_given) == "".join(right_given)
    ):
        return True
    if (
        allow_omitted_middle_initial and len(left_given) != len(right_given)
        and not any(isinstance(item, dict) and item.get("suffix") for item in (left, right))
    ):
        short, long, full_fields = (
            (left_given, right_given, right_fields) if len(left_given) < len(right_given)
            else (right_given, left_given, left_fields)
        )
        if _matches_with_middle_initial_omitted(short, long, full_fields):
            return True
    if (
        len(left_given) != len(right_given)
        and not any(
            isinstance(item, dict) and item.get("suffix") for item in (left, right)
        )
    ):
        short, long = (
            (left_given, right_given) if len(left_given) < len(right_given)
            else (right_given, left_given)
        )
        if (
            all(len(token) > 1 for token in (*short, *long))
            and any(
                long[offset:offset + len(short)] == short
                for offset in range(len(long) - len(short) + 1)
            )
        ):
            return None
    # A given name that is a prefix of the other ("Josh" / "Joshua") may be a
    # short form: undetermined, while any later hard conflict still mismatches.
    # Two-letter given names ("Li" / "Liang") are complete names, not short forms,
    # and so is a romanised compound ("Wei" / "Weiwei", see _COMPOUND_EXTENSION).
    # A full name after the prefix ("Mohammad Ali" / "MohammadTaghi") is not one;
    # a one-letter extension ("Kui" / "Kuii") stays with the single-typo gate.
    short_form = False
    for index, (left_token, right_token) in enumerate(zip(left_given, right_given)):
        if left_token == right_token:
            continue
        short_side = left_given if len(left_token) < len(right_token) else right_given
        short_token, long_token = sorted((left_token, right_token), key=len)
        if (
            len(short_token) >= 3
            and len(long_token) - len(short_token) > 1
            and long_token.startswith(short_token)
            and not _COMPOUND_EXTENSION.fullmatch(long_token[len(short_token):])
            and all(len(token) == 1 for token in short_side[index + 1:])
        ):
            short_form = True
            continue
        if (
            len(left_token) > 1 and len(right_token) == 1
            and right_token == left_token[0]
        ):
            return None
        if len(left_token) == 1 and left_token == right_token[0]:
            continue
        if len(right_token) == 1 and right_token == left_token[0]:
            continue
        return False
    if short_form:
        return None
    return True if len(left_given) == len(right_given) else None


# Spelling variants the folded comparison above cannot see. Folding turns "J.-P."
# into the one token "jp", "García-Márquez" into one word and "King Jr." into a
# two-word family. The public entry point reads those variants explicitly. A
# variant reading can only add evidence: it never turns None into False, and the
# one new False (two generational suffixes that differ) needs both sides to state one.

_NAME_TEXT_KEYS = ("name", "given", "family", "particle")
_NAME_SEPARATORS = str.maketrans({"-": " ", "'": " ", "’": " "})


def _map_name_text(value: object, convert) -> object:
    """Apply ``convert`` to the text of a printed or structured author name."""
    if isinstance(value, str):
        return convert(value)
    if isinstance(value, dict):
        return {
            key: convert(item) if key in _NAME_TEXT_KEYS and isinstance(item, str) else item
            for key, item in value.items()
        }
    return value


def _split_name_separators(text: str) -> str:
    return text.translate(_NAME_SEPARATORS)


def _generational_suffix(text: str) -> str | None:
    folded = _fold_author(text)
    return folded if folded in _NAME_SUFFIXES else None


# Printed exactly so: "J.R." or "I.I." are initials, never a suffix.
_PRINTED_SUFFIX = re.compile(r"(?:Jr|Sr)\.?|II|III|IV")


def _printed_suffix(text: str) -> str | None:
    return _fold_author(text) if _PRINTED_SUFFIX.fullmatch(text.strip()) else None


def _split_generational_suffix(value: object) -> tuple[object, str | None]:
    """Return the name without its generational suffix, and the folded suffix.

    A printed name carries it as "Family, Given, Jr.", in BibTeX "Family, Jr.,
    Given", or after a given-name-first name ("John A. Smith Jr.", "John A.
    Smith, Jr."); a structured one as ``suffix`` or as the last word of ``family``.
    """
    if isinstance(value, str):
        words = value.split()
        if (
            "," not in value and len(words) == 3 and _printed_suffix(words[-1])
            and re.fullmatch(r"[A-Z]{1,4}", words[1])
        ):
            return f"{words[0]} {words[1]}", _printed_suffix(words[-1])  # Vancouver "King ML Jr"
        parts = [part.strip() for part in value.split(",")]
        if len(parts) == 3 and _printed_suffix(parts[1]):
            return f"{parts[0]}, {parts[2]}", _printed_suffix(parts[1])
        if len(parts) == 3 and _printed_suffix(parts[2]):
            return f"{parts[0]}, {parts[1]}", _printed_suffix(parts[2])
        plain = value.replace(",", " ").split()
        if (
            len(plain) >= 3 and _printed_suffix(plain[-1])
            and (len(parts) == 1 or len(parts) == 2 and _printed_suffix(parts[1]))
        ):
            return " ".join(plain[:-1]), _printed_suffix(plain[-1])
        return value, None
    if not isinstance(value, dict):
        return value, None
    family_words = (_string_value(value.get("family")) or "").split()
    tail = _printed_suffix(family_words[-1]) if len(family_words) > 1 else None
    field = _string_value(value.get("suffix"))
    suffix = _generational_suffix(field) if field else tail
    if suffix is None:
        return value, None
    stripped = {key: item for key, item in value.items() if key != "suffix"}
    if tail:
        stripped["family"] = " ".join(family_words[:-1])
    if "family" in stripped or "given" in stripped:
        stripped.pop("name", None)  # it printed the suffix; rebuilt from the fields
    return stripped, suffix


def _name_parts_pair(
    left: object, right: object,
) -> tuple[tuple[str, tuple[str, ...]], tuple[str, tuple[str, ...]]] | None:
    """(family, given tokens) of both names, read as ``_author_name_spelling_equivalent`` does."""
    left_fields, right_fields = _author_name_fields(left), _author_name_fields(right)
    if left_fields is None or right_fields is None:
        return None
    parts = []
    for own, other in ((left_fields, right_fields), (right_fields, left_fields)):
        name, family, given, particle = own
        _name, other_family, _given, other_particle = other
        parts.append(_author_name_parts(
            name, family=family, given=given, particle=particle,
            known_family=(
                " ".join(part for part in (other_particle, other_family) if part)
                if family is None and other_family is not None else None
            ),
        ))
    return None if parts[0] is None or parts[1] is None else (parts[0], parts[1])


# Folded (given, diminutive) pairs common enough that a byline may print either.
_GIVEN_NAME_DIMINUTIVES = frozenset(
    frozenset((record["name"], short))
    for record in record_list("curated_records", "given_name_short_forms", ("name", "short_forms"))
    for short in record["short_forms"]
)


def _shares_a_surname(short: list[str], long: list[str]) -> bool:
    """Whether ``short`` is ``long`` with whole surname words left out.

    The words kept must include a surname, not only a particle ("Le" of "Le
    Roux"), and a word left out must not be a one-letter prefix that an
    apostrophe split off ("O" of "O'Brien").
    """
    for kept, dropped in ((long[:len(short)], long[len(short):]), (long[-len(short):], long[:-len(short)])):
        if (
            kept == short
            and any(word not in _FAMILY_PARTICLES for word in short)
            and all(len(word) > 1 for word in dropped)
        ):
            return True
    return False


def _family_given_reading(family: str, given: tuple[str, ...]) -> dict[str, str]:
    return {"family": family, **({"given": " ".join(given)} if given else {})}


def _boundaries_differ_on_spelled_names(
    left: object, right: object, left_given: tuple[str, ...], right_given: tuple[str, ...],
    dropped: list[str],
) -> bool:
    """Whether two stated given/family boundaries cut a spelled name at different places.

    "North, Ada Marie" against given "Ada", family "Marie North": both name the
    boundary, the fully spelled given names differ, and the family word one side
    leaves out ("Marie") is a name, not a particle. That is a difference, not an
    undetermined shared surname.
    """
    return (
        _states_family_boundary(left) and _states_family_boundary(right)
        and bool(left_given) and bool(right_given)
        and all(len(token) > 1 for token in (*left_given, *right_given))
        and "".join(left_given) != "".join(right_given)
        and any(word not in _FAMILY_PARTICLES for word in dropped)
    )


def _initials_after_family(value: object) -> object:
    """Read the initials of a record that states only the family apart ("Virtaniemi JA")."""
    if not isinstance(value, dict) or value.get("given") or value.get("literal"):
        return value
    name, family = _string_value(value.get("name")), _string_value(value.get("family"))
    if name is None or family is None or not name.startswith(f"{family} "):
        return value
    initials = name[len(family):].strip()
    if not _INITIALS_BLOCK.fullmatch(initials):
        return value
    return {**value, "given": " ".join(initials.replace("-", ""))}


def _surname_word_among_initials(plain: object, structured: object) -> bool:
    """Whether a surname-first name counts words of a double surname as given names.

    "Olsson AR" is given "Å", family "Reckner Olsson", and "de Zinis LOR" is given
    "L O", family "Redaelli de Zinis": every initial is accounted for, in order.
    """
    if not isinstance(plain, str) or not isinstance(structured, dict) or "," in plain:
        return False
    *kept, initials = plain.split() or [""]
    given, family = _string_value(structured.get("given")), _string_value(structured.get("family"))
    if given is None or family is None or not _INITIALS_BLOCK.fullmatch(initials):
        return False
    kept = (_normalized_author_text(" ".join(kept)) or "").split()
    words = (_normalized_author_text(family) or "").split()
    dropped = words[:-len(kept)] if kept else []
    return bool(dropped) and _shares_a_surname(kept, words) and words[-len(kept):] == kept and (
        "".join(_fold_author(word)[:1] for word in (*re.findall(r"[^\W\d_]+", given), *dropped))
        == initials.replace("-", "").casefold()
    )


def _unsettled_name_reading(left: object, right: object, allow_middle: bool) -> bool:
    """Whether the names agree under a reading that can suggest, never prove, one person.

    * One family is a proper prefix or suffix of the other ("García" / "García
      Márquez", "Driessche, G. van den" / "van den Driessche", a record whose
      given name carries "George van den"): a double surname or particle one side
      leaves out, or moves into the given names. The given names must still agree.
    * A record with given and family swapped (given "Zhang", family "Wei") read
      against the cited "Zhang, W.". Only a structured record is swapped.
    * The same family with a common diminutive of the first given name ("Gates,
      Bill" / "William H. Gates"): perhaps the same person, never proof of it.
    * A word of a double surname counted among the initials.
    """
    if _surname_word_among_initials(left, right) or _surname_word_among_initials(right, left):
        return True
    parts = _name_parts_pair(
        _map_name_text(left, _split_name_separators),
        _map_name_text(right, _split_name_separators),
    )
    if parts is None:
        return False
    (left_family, left_given), (right_family, right_given) = parts
    if (
        left_family == right_family and left_given and right_given
        and frozenset((left_given[0], right_given[0])) in _GIVEN_NAME_DIMINUTIVES
    ):
        return True
    short, long = sorted((left_family.split(), right_family.split()), key=len)
    dropped = long[len(short):] if long[:len(short)] == short else long[:len(long) - len(short)]
    if (
        len(short) < len(long) and _shares_a_surname(short, long)
        and not _boundaries_differ_on_spelled_names(
            left, right, left_given, right_given, dropped,
        )
    ):
        family = " ".join(short)
        if _author_name_spelling_equivalent(
            _family_given_reading(family, left_given),
            _family_given_reading(family, right_given),
            allow_omitted_middle_initial=allow_middle,
        ) is not False:
            return True
    for value, (family, given), other in (
        (left, parts[0], parts[1]), (right, parts[1], parts[0]),
    ):
        if (
            isinstance(value, dict)
            and _string_value(value.get("given")) and _string_value(value.get("family"))
            and len(given) == 1 and len(given[0]) > 1 and len(family.split()) == 1
            and _author_name_spelling_equivalent(
                _family_given_reading(*other), _family_given_reading(given[0], (family,)),
                allow_omitted_middle_initial=allow_middle,
            ) is True
        ):
            return True
    return False


def _author_name_equivalent(
    left: object, right: object, *, allow_omitted_middle_initial: bool = True,
) -> bool | None:
    left, right = _initials_after_family(left), _initials_after_family(right)
    left_base, left_suffix = _split_generational_suffix(left)
    right_base, right_suffix = _split_generational_suffix(right)
    if left_suffix and right_suffix and left_suffix != right_suffix:
        return False  # King Jr. and King Sr. are two people
    result = _author_name_spelling_equivalent(
        left, right, allow_omitted_middle_initial=allow_omitted_middle_initial,
    )
    if result is True:
        return True
    if left_suffix or right_suffix:
        # A suffix stated by one side is no evidence against the other. Compare
        # without it, and without the omitted-middle-initial leniency that the
        # folded comparison also withholds from suffixed names.
        allow_omitted_middle_initial = False
        if _author_name_spelling_equivalent(
            left_base, right_base, allow_omitted_middle_initial=False,
        ) is True:
            return True
    unconfirmed_initials = False
    for convert in (_split_name_separators, _expand_german_umlauts):
        # Hyphen/apostrophe as a word break ("J.-P." = "J. P.", "García-Márquez" =
        # "García Márquez"); ä/ö/ü written ae/oe/ue, only when the text has the umlaut.
        reading = (_map_name_text(left_base, convert), _map_name_text(right_base, convert))
        if reading == (left_base, right_base):
            continue
        if _author_name_spelling_equivalent(
            *reading, allow_omitted_middle_initial=allow_omitted_middle_initial,
        ) is True:
            return True
        # Initials on the right ("Jean-Pierre" / "J.-P.") cannot confirm the full
        # name on the left, but when they fit it they do not contradict it either.
        unconfirmed_initials = unconfirmed_initials or _author_name_spelling_equivalent(
            *reversed(reading), allow_omitted_middle_initial=allow_omitted_middle_initial,
        ) is True
    if unconfirmed_initials or _unsettled_name_reading(left_base, right_base, allow_omitted_middle_initial):
        return None
    return result
