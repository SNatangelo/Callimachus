"""Author-name equivalence across hyphen, double-surname, suffix and umlaut variants.

A correctly cited name must not be reported as a different person (A4-1), and a
different person must never be reported as the same one.
"""

import pytest

from core.resolve.biblio_author_names import _author_name_equivalent, _same_words_split_differently
from core.resolve.biblio_authors_status import _authors_status
from core.resolve.matching.authors import (
    _anchored_metadata_author_conflict,
    _german_umlaut_transliteration,
)


def rec(given, family, **extra):
    record = {"name": " ".join(part for part in (given, family) if part)}
    if given:
        record["given"] = given
    if family:
        record["family"] = family
    record.update(extra)
    return record


TRUE_CASES = [
    ("Sartre, J.-P.", rec("Jean-Paul", "Sartre")),
    ("Sartre, J. P.", rec("Jean-Paul", "Sartre")),
    ("Sartre, J.", rec("Jean-Paul", "Sartre")),
    ("Kim, J.-H.", rec("Ji-Hoon", "Kim")),
    ("Kim, J. H.", rec("Ji-Hoon", "Kim")),
    ("Kim, Ji Hoon", rec("Ji-Hoon", "Kim")),
    ("Kim, Jihoon", rec("Ji-Hoon", "Kim")),
    ("Cheng, S. Y. S.", rec("Susanna Y.-S.", "Cheng")),
    ("García-Márquez, G.", rec("Gabriel", "García Márquez")),
    ("Rodriguez Abreu, D.", rec("Delvys", "Rodríguez-Abreu")),
    ("O Brien, M.", rec("Mary", "O’Brien")),
    ("King, M. L.", rec("Martin L.", "King Jr.")),
    ("King, Jr., Martin L.", rec("Martin L.", "King", suffix="Jr.")),
    ("King, M. L., Jr.", rec("Martin L.", "King", suffix="Jr.")),
    ("King, M. L., Jr.", rec("Martin L.", "King Jr.")),
    ("Mueller, J.", rec("Jörg", "Müller")),
    ("Müller, J.", rec("Jörg", "Mueller")),
]

UNSETTLED_CASES = [  # partial double surname, omitted or moved particle, swapped record
    ("García, G.", rec("Gabriel", "García Márquez")),
    ("García, G. M.", rec("Gabriel", "García Márquez")),
    ("Driessche, G.", rec("George", "van den Driessche")),
    ("Driessche, G. van den", rec("George", "van den Driessche")),
    ("van den Driessche, G.", rec("George van den", "Driessche")),
    ("García Márquez, G.", rec("Gabriel García", "Márquez")),
    ("García, G.", rec("Gabriel", "García-Márquez")),
    ("Zhang, W.", rec("Zhang", "Wei")),
]

FALSE_CASES = [  # different people stay different
    ("MacDonald, S.", rec("Steve", "McDonald")),
    ("LeCun, X.", rec("Yann", "LeCun")),
    ("LeBrun, Y.", rec("Yann", "LeCun")),
    ("LeCun, Yves", rec("Yann", "LeCun")),
    ("Weinberg, A. R.", rec("Robert A.", "Weinberg")),
    ("Smith, J. B.", rec("John A.", "Smith")),
    ("Sartre, J.-M.", rec("Jean-Paul", "Sartre")),
    ("Kim, J.-H.", rec("Min-Jun", "Kim")),
    ("García, X.", rec("Gabriel", "García Márquez")),
    ("Driessche, X. van den", rec("George", "van den Driessche")),
    ("Muller, J.", rec("Jörg", "Mueller")),  # no umlaut on the cited side, none gained
    ("Mueller, J.", rec("Jim", "Muller")),  # nothing carries an umlaut
    ("King, M. L., Sr.", rec("Martin L.", "King", suffix="Jr.")),
    ("King, Sr., Martin L.", rec("Martin L.", "King Jr.")),
    ("King, M. L., Jr.", rec("Martin L.", "King", suffix="Sr.")),
]


@pytest.mark.parametrize(("cited", "record"), TRUE_CASES)
def test_variant_spelling_of_the_same_person_is_equivalent(cited, record):
    assert _author_name_equivalent(cited, record) is True


@pytest.mark.parametrize(("cited", "record"), UNSETTLED_CASES)
def test_partial_family_or_moved_particle_is_undetermined_never_a_mismatch(cited, record):
    assert _author_name_equivalent(cited, record) is None
    assert _author_name_equivalent(record, cited) is None


@pytest.mark.parametrize(("cited", "record"), FALSE_CASES)
def test_different_people_are_not_made_equivalent(cited, record):
    assert _author_name_equivalent(cited, record) is False


def test_dotted_hyphenated_initials_do_not_join_into_one_token():
    # "J.-H." is two initials: it must not equal the one-word given name "Jihoon"
    # by accident, nor fail against the hyphenated "Ji-Hoon".
    assert _author_name_equivalent("Kim, Jihoon", rec("Ji-Hoon", "Kim")) is True
    assert _author_name_equivalent("Kim, J.-H.", rec("Ji-Hoon", "Kim")) is True
    assert _author_name_equivalent("Kim, J.-H.", rec("Jae-Won", "Kim")) is False


def test_author_list_with_hyphenated_names_is_not_a_mismatch():
    status = _authors_status(
        ["Kim, J.-H.", "Cheng, S. Y.-S.", "Sartre, J.-P."],
        [rec("Ji-Hoon", "Kim"), rec("Susanna Y.-S.", "Cheng"), rec("Jean-Paul", "Sartre")],
    )
    assert status[1] != "authors_mismatch"
    assert status[0] == "match"


def test_author_list_with_a_different_hyphenated_name_is_still_a_mismatch():
    status = _authors_status(
        ["Kim, J.-H.", "Sartre, J.-M."],
        [rec("Ji-Hoon", "Kim"), rec("Jean-Paul", "Sartre")],
    )
    assert status == ("mismatch", "authors_mismatch")


def test_umlaut_transliteration_needs_the_umlaut_itself():
    assert _german_umlaut_transliteration("mueller", "müller") is True
    assert _german_umlaut_transliteration("Müller", "Mueller") is True
    assert _german_umlaut_transliteration("mueller", "muller") is False
    assert _german_umlaut_transliteration("muller", "müller") is False
    assert _german_umlaut_transliteration("schroeder", "schröder") is True
    assert _german_umlaut_transliteration("smith", "müller") is False


@pytest.mark.parametrize(("cited", "matched", "conflict"), [
    ("mueller", "müller", False),
    ("müller", "mueller", False),
    ("mueller", "muller", True),
    ("mueller", "meier", True),
])
def test_first_author_refutation_accepts_german_transliteration(cited, matched, conflict):
    profile = {
        "author_match": False, "title_overlap": 1.0,
        "cited_first_author": cited, "matched_first_author": matched,
    }
    assert _anchored_metadata_author_conflict(profile, cited) is conflict


def test_adjudication_does_not_refute_mueller_against_mueller_with_umlaut():
    from tests.test_bibliographic_adjudication import _direct_crossref_author_case, _evidence
    from core.resolve.bibliographic_adjudication import adjudicate_bibliographic_evidence

    def kinds(cited, observed):
        ref, result, attempt = _direct_crossref_author_case(cited, observed)
        verdict = adjudicate_bibliographic_evidence(
            ref, status="resolved", evidence=_evidence(), result=result, attempts=[attempt],
        )
        return [item["kind"] for item in verdict["refutations"]]

    assert "author_mismatch" not in kinds("Mueller", "Müller")
    assert "author_mismatch" in kinds("Mueller", "Meier")


@pytest.mark.parametrize("cited, record, expected", [
    # Unspaced initials that fold to "jr", "ii" or "sr" are initials, not a suffix.
    ("Smith, J.R.", {"family": "Smith"}, None),
    ("Smith, J.R.", rec("Xavier", "Smith Jones"), False),
    ("Ivanov, I.I.", rec("Petr", "Ivanov"), False),
    ("Smith, S.R.", rec("Xavier", "Smith"), False),
])
def test_unspaced_initials_are_not_a_generational_suffix(cited, record, expected):
    assert _author_name_equivalent(cited, record) is expected


@pytest.mark.parametrize("cited, record, expected", [
    # A particle alone is not a shared surname; an apostrophe prefix is part of it.
    ("Le, T.", rec("Thomas", "Le Roux"), False),
    ("O'Brien, K.", rec("Kevin", "Brien"), False),
    ("Brien, K.", rec("Kevin", "O'Brien"), False),
    ("Roux, T.", rec("Thomas", "Le Roux"), None),
    ("Kim, J.", rec("Ji", "Kim-Park"), None),
    # A stated given/family cut that disagrees is never re-joined into one spelling.
    ("Webster, Brandon Richard", rec("Brandon", "RichardWebster"), False),
    ("Brandon Richard Webster", rec("Brandon", "RichardWebster"), True),
    ("Sánchez Fernández, Luis", rec("Luis", "Sánchez-Fernández"), True),
    # A common diminutive: perhaps the same person, never proof of it.
    ("Gates, Bill", rec("William H.", "Gates"), None),
    ("Smith, Bob", "Smith, Robert", None),
    ("Gates, Bill", rec("Melinda", "Gates"), False),
    ("Jones, Bob", "Smith, Robert", False),
    # A swapped record: which side swapped is unknown, so never a match.
    ("Smith, J.", rec("Smith", "Jones"), None),
    # Vancouver initials followed by a generational suffix.
    ("King ML Jr", rec("Martin Luther", "King", suffix="Jr."), True),
    ("King ML Jr", rec("Martin Luther", "King"), True),
    ("King ML Sr", rec("Martin Luther", "King", suffix="Jr."), False),
    ("King CS Jr", rec("Martin Luther", "King", suffix="Jr."), False),
])
def test_deferred_a4_name_readings(cited, record, expected):
    assert _author_name_equivalent(cited, record) is expected


@pytest.mark.parametrize(("cited", "record", "expected"), [
    # Both sides state where given ends, at different places, over the same words:
    # possibly one compound surname split differently, so undetermined, never an
    # accusation (finding 3, review finding 5).
    ("North, Ada Marie", rec("Ada", "Marie North"), None),
    ("Marie North, Ada", rec("Ada Marie", "North"), None),
    ("Garcia Marquez, Gabriel", rec("Gabriel Garcia", "Marquez"), None),
    ("Garcia Marquez, G.", rec("Gabriel Garcia", "Marquez"), None),
    ("Bonham Carter, Helena", rec("Helena Bonham", "Carter"), None),
    ("Lloyd Webber, Andrew", rec("Andrew Lloyd", "Webber"), None),
    ("Santos, Maria Silva", rec("Maria", "Silva Santos"), None),
    # Different words cut at different places are two people.
    ("North, Ada Mary", rec("Ada", "Marie North"), False),
    ("Garcia Marquez, Gabriel", rec("Gabriela Garcia", "Marquez"), False),
    # A stated cut with the same given names keeps the undetermined double surname.
    ("Garcia, Gabriel", rec("Gabriel", "Garcia Marquez"), None),
    # A particle-only shared family is no shared surname, with initials or spelled (finding 9).
    ("Le, Quoc", rec("Quoc", "Le Roux"), False),
    ("Le, Q.", rec("Quoc", "Le Roux"), False),
    ("Le, Quoc", "Le Roux, Quoc", False),
    # One extra trailing surname after a real shared surname stays undetermined.
    ("Riquelme, Carlos", rec("Carlos", "Riquelme Ruiz"), None),
])
def test_stated_boundaries_and_particle_only_families(cited, record, expected):
    assert _author_name_equivalent(cited, record) is expected
    assert _author_name_equivalent(record, cited) is expected


@pytest.mark.parametrize(("cited", "matched", "conflict"), [
    ("Müller", "Mueller", False),
    ("Mueller", "Müller", False),
    ("Muller", "Mueller", True),
    ("Müller", "Meier", True),
])
def test_title_collision_guard_accepts_german_transliteration(cited, matched, conflict):
    from core.resolve.matching.authors import _genuine_author_conflict

    profile = {"title_overlap": 0.2, "cited_first_author": cited, "matched_first_author": matched}
    assert _genuine_author_conflict(profile) is conflict


@pytest.mark.parametrize(("cited", "record"), [
    ("Garcia Marquez, Gabriel", rec("Gabriel Garcia", "Marquez")),
    ("Bonham Carter, Helena", rec("Helena Bonham", "Carter")),
    ("Lloyd Webber, Andrew", rec("Andrew Lloyd", "Webber")),
    ("Santos, Maria Silva", rec("Maria", "Silva Santos")),
])
def test_compound_surname_split_differently_is_never_an_authors_mismatch(cited, record):
    status = _authors_status([cited, "Kim, J.-H."], [record, rec("Ji-Hoon", "Kim")])
    assert status[0] != "mismatch"
    assert status[1] != "authors_mismatch"


def test_different_words_split_differently_remain_an_authors_mismatch():
    status = _authors_status(["North, Ada Mary"], [rec("Ada", "Marie North")])
    assert status == ("mismatch", "authors_mismatch")


@pytest.mark.parametrize(("left", "right", "same"), [
    (("li", "wang"), ("wang", "li"), False),                       # order matters
    (("wei", "chen", "lee"), ("wei", "lee", "chen"), False),
    (("gabriel", "j", "garcia", "marquez"), ("gabriel", "garcia", "marquez"), True),
    (("g", "garcia", "m"), ("gabriel", "g", "marquez"), True),     # no greedy dead end
    (("gabriel", "garcia", "marquez"), ("gabriel", "lopez", "garcia", "marquez"), False),
])
def test_same_words_split_differently_reads_names_in_order(left, right, same):
    assert _same_words_split_differently(left, right) is same
    assert _same_words_split_differently(right, left) is same


@pytest.mark.parametrize("left,right,expected", [
    ("J.-P. Dupont", "Jean-Pierre Dupont", True),
    ("Jean-Pierre Dupont", "J.-P. Dupont", None),  # the record cannot confirm the full name
    ("Ming-Wei Chang", "M.-T. Chang", False),
    ("Smith, J. A.", "John A. Smith Jr.", True),
    ("Smith, J. A., Jr.", "John A. Smith, Jr.", True),
    ("Smith, J. A., Jr.", "John A. Smith Sr.", False),
    ("Smith, K. A.", "John A. Smith Jr.", False),
])
def test_hyphenated_initials_and_trailing_suffix_on_a_plain_record(left, right, expected):
    assert _author_name_equivalent(left, right) is expected
