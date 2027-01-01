"""A chapter cited with its own book's DOI is yellow only when it provably belongs to that book.

The book's authors and printed title are not enough (an invented chapter can be put
in a real book): the entry's ISBN or publisher must also be the book's own, and
discovery must find the chapter's own record in the book (the offline fixture finds
"Boosting and Additive Trees"; see test_book_chapter_discovery).
Without that proof the reference is unverified; it is never accused or fully verified.
"""

from __future__ import annotations

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve.adjudication_book_membership import declared_book_membership
from tests.test_resolve_declared_doi_entry_identity import (  # noqa: F401
    _DISCOVERABLE_CHAPTERS, _ESL_BOOK_DOI, _HIGGS_DOI, _MICCAI_BOOK_DOI, _RECORDS, _accused, _offline, _resolve,
)

_HEAD = "Hastie, T., Tibshirani, R., & Friedman, J. (2009). Boosting and additive trees. "
_BOOK = "In The elements of statistical learning (pp. 337-387). "
_DOI = f"https://doi.org/{_ESL_BOOK_DOI}"
_YELLOW = "verified_with_identifier_error"


def _is_unverified(result: dict) -> bool:
    return (
        not _accused(result)
        and result["status"] == "identifier_mismatch"
        and result["reference_status_tag"] not in {"verified", _YELLOW, "suspected_fabricated"}
    )


@pytest.mark.parametrize("isbn", [
    "978-0-387-84857-0",  # the record's first ISBN, hyphenated
    "9780387848587",
    "0-387-84857-6",      # the same book's ISBN-10
])
def test_chapter_proven_by_the_books_isbn_is_yellow(isbn):
    result = _resolve(f"{_HEAD}{_BOOK}Springer. ISBN {isbn}. {_DOI}")

    assert not _accused(result)
    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == _YELLOW
    assert result["fabrication_risk"] == "medium"
    assert "registered to the book that contains the cited chapter" in result["tag_reason"]
    assert "ISBN" in result["tag_reason"]
    # No other DOI was recovered: the declared DOI is the book's own.
    assert not result.get("identifier_error_recovered")


def test_chapter_proven_by_the_books_publisher_is_yellow():
    result = _resolve(f"{_HEAD}{_BOOK}Springer New York. {_DOI}")

    assert not _accused(result)
    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == _YELLOW
    assert result["fabrication_risk"] == "medium"
    assert "publisher" in result["tag_reason"]


def test_corroborated_chapter_without_isbn_or_publisher_is_unverified():
    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}{_DOI}"))


@pytest.mark.parametrize("printed", ["Springer. ", "Springer-Verlag. ", "New York: Springer. "])
def test_publisher_listed_as_equivalent_proves_membership(printed):
    # "Springer" and "Springer New York" are one
    # publisher because the equivalence data lists them together.
    result = _resolve(f"{_HEAD}{_BOOK}{printed}{_DOI}")

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW
    assert "publisher" in result["tag_reason"]


@pytest.mark.parametrize("printed", ["Springer Publishing Company. ", "Springer Science. "])
def test_publisher_not_listed_as_equivalent_is_no_agreement(printed):
    # A longer, unlisted name that only contains a listed one is another publisher.
    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}{printed}{_DOI}"))


def test_publisher_that_disagrees_is_unverified():
    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}Elsevier. {_DOI}"))


@pytest.mark.parametrize("publisher", ["", "Springer New York. "])
def test_isbn_that_disagrees_is_unverified_even_with_the_publisher(publisher):
    result = _resolve(f"{_HEAD}{_BOOK}{publisher}ISBN 978-0-19-852663-6. {_DOI}")

    assert _is_unverified(result)


def test_invented_chapter_with_the_books_title_publisher_and_isbn_is_unverified():
    result = _resolve(
        "Marchetti, L., & Okafor, N. (2009). Adaptive triage with boosted trees. "
        f"{_BOOK}Springer New York. ISBN 978-0-387-84857-0. {_DOI}"
    )

    assert _is_unverified(result)


@pytest.mark.parametrize("head", ["et al. ", "Marchetti, L., & Okafor, N. (2018). ", ""])
def test_editor_only_book_is_never_yellow(head):
    result = _resolve(
        f"{head}Adaptive triage of tumour margins with boosted trees. In: Medical Image "
        "Computing and Computer Assisted Intervention – MICCAI 2018. Springer International "
        f"Publishing; 2018. p. 401-433. https://doi.org/{_MICCAI_BOOK_DOI}"
    )

    assert not _accused(result)
    assert result["reference_status_tag"] not in {"verified", _YELLOW}


def test_journal_article_doi_is_unaffected():
    result = _resolve(
        "Higgs, P. W. (1964). Broken symmetries and the masses of gauge bosons. "
        "Physical Review Letters, 13(16), 508-509. "
        f"https://doi.org/{_HIGGS_DOI}"
    )

    assert not _accused(result)
    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == "verified"


@pytest.mark.parametrize("raw, expected", [
    (f"{_HEAD}{_BOOK}Springer. ISBN 0-387-84857-6. {_DOI}", "isbn"),
    (f"{_HEAD}{_BOOK}Springer New York. {_DOI}", "publisher"),
    (f"{_HEAD}{_BOOK}Springer. {_DOI}", "publisher"),
    (f"{_HEAD}{_BOOK}Springer Publishing Company. {_DOI}", None),
    # A declared ISBN the record does not list vetoes the publisher agreement.
    (f"{_HEAD}{_BOOK}Springer New York. ISBN 978-0-19-852663-6. {_DOI}", None),
    # Not by the book's authors (an edited volume): the publisher is still its membership
    # proof, and only discovery of the chapter's own record makes it yellow (21 Dec 2026).
    (f"Marchetti, L. (2009). Boosting and additive trees. {_BOOK}Springer New York. {_DOI}", "publisher"),
])
def test_declared_book_membership_proof(raw, expected):
    from core.resolve.adjudication_doi import _declared_book_doi_of_cited_part
    from core.parse.parsing_common import _make_reference, default_parse_references
    from core.resolve import service as resolve_service

    refs = default_parse_references(raw)
    ref = refs[0] if len(refs) == 1 else _make_reference(1, raw)
    result = resolve_service.resolve(ref)
    target = {**result, "_selected_crossref_title_context": {
        "provider": "crossref", "record_id": _ESL_BOOK_DOI,
        "primary_title": "The Elements of Statistical Learning: Data Mining, Inference, and Prediction",
        "scoring_message": {
            "author": _RECORDS[_ESL_BOOK_DOI.casefold()]["author"],
            "issued": {"date-parts": [[2009]]},
        },
        "publisher": "Springer New York", "isbn": ["9780387848570", "9780387848587"],
    }}
    assert declared_book_membership(ref, target) == expected
    assert _declared_book_doi_of_cited_part(ref, target) is not None or expected is None


# --- review fixes: publisher search scope, ISBN veto, container end, year ---

_WILEY_DOI = "10.1002/9781119999999"
_RECORDS[_WILEY_DOI.casefold()] = {
    "DOI": _WILEY_DOI, "type": "book", "title": ["The Wiley Guide to Statistical Triage"],
    "author": [
        {"given": "Ada", "family": "North", "sequence": "first"},
        {"given": "Ben", "family": "Wiley", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2015]]}, "publisher": "Wiley", "ISBN": ["9781119999997"],
}
_WILEY_CHAPTER = {
    "DOI": f"{_WILEY_DOI}.ch1", "type": "book-chapter", "title": ["Sampling the Invented"],
    "container-title": ["The Wiley Guide to Statistical Triage"], "ISBN": ["9781119999997"],
    "author": [{"given": "Ada", "family": "North", "sequence": "first"}],
    "issued": {"date-parts": [[2015]]}, "publisher": "Wiley", "score": 90.0,
}


@pytest.fixture(autouse=True)
def _wiley_discovery(monkeypatch):
    monkeypatch.setitem(_DISCOVERABLE_CHAPTERS, "sampling the invented", _WILEY_CHAPTER)


_WILEY = "North, A. (2015). Sampling the invented. In The Wiley guide to statistical triage (pp. 1-9). "
_NO_ISBN_DOI = "10.1007/978-1-4000-0000-1"
_RECORDS[_NO_ISBN_DOI.casefold()] = {
    **{k: v for k, v in _RECORDS[_ESL_BOOK_DOI.casefold()].items() if k != "ISBN"}, "DOI": _NO_ISBN_DOI,
}
_WRONG_ISBN13, _WRONG_ISBN10 = "978-0-19-852663-6", "0198526636"
_RIGHT_ISBN13 = "978-0-387-84857-0"


def test_publisher_word_inside_the_book_title_or_author_head_is_not_the_publisher():
    assert _is_unverified(_resolve(f"{_WILEY}https://doi.org/{_WILEY_DOI}"))
    assert _is_unverified(_resolve(
        "North, A., & Wiley, B. (2015). Sampling the invented. In The Wiley guide to "
        f"statistical triage (pp. 1-9). https://doi.org/{_WILEY_DOI}"
    ))


def test_publisher_printed_outside_the_title_and_authors_is_yellow():
    result = _resolve(f"{_WILEY}Wiley. https://doi.org/{_WILEY_DOI}")

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW
    assert "publisher" in result["tag_reason"]


@pytest.mark.parametrize("printed", [
    f"ISBN {_RIGHT_ISBN13.replace('0', '1', 1)}",   # labelled, bad checksum
    f"ISBN 978-0-387-84857-0x",                      # labelled, malformed
    f"ISBN {_WRONG_ISBN13} 2009",                    # labelled, valid but another book, then digits
    f"ISBN 0-387-84857-7",                           # labelled ISBN-10, bad checksum
])
def test_declared_isbn_that_is_invalid_or_another_books_never_lets_the_publisher_prove(printed):
    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}Springer New York. {printed}. {_DOI}"))


def test_declared_isbn_against_a_record_without_isbns_is_no_proof():
    doi = f"https://doi.org/{_NO_ISBN_DOI}"

    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}Springer New York. ISBN {_RIGHT_ISBN13}. {doi}"))
    # The publisher agrees, but a book record without ISBNs cannot place the
    # chapter's own record in the book: still unverified, never accused.
    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}Springer New York. {doi}"))


@pytest.mark.parametrize("bare", [_WRONG_ISBN13, _WRONG_ISBN13.replace("-", ""), _WRONG_ISBN10, "0-19-852663-6"])
def test_unlabelled_isbn_shaped_token_is_a_declared_isbn(bare):
    assert _is_unverified(_resolve(f"{_HEAD}{_BOOK}Springer New York. {bare}. {_DOI}"))


def test_unlabelled_isbn_of_the_book_proves_membership_and_the_doi_is_no_isbn():
    result = _resolve(f"{_HEAD}{_BOOK}Springer. {_RIGHT_ISBN13}. {_DOI}")

    assert result["reference_status_tag"] == _YELLOW
    assert "ISBN" in result["tag_reason"]
    # The book's own DOI embeds an ISBN-shaped string: it is not a declared ISBN.
    assert _resolve(f"{_HEAD}{_BOOK}Springer New York. {_DOI}")["reference_status_tag"] == _YELLOW


@pytest.mark.parametrize("container", [
    "In The elements of statistical learning with Python: a primer (pp. 337-387). ",
    "In The elements of statistical learning: a primer (pp. 337-387). ",
    "In The elements of statistical learning and more (pp. 337-387). ",
])
def test_a_longer_container_title_is_another_book(container):
    assert _is_unverified(_resolve(f"{_HEAD}{container}Springer New York. {_DOI}"))


@pytest.mark.parametrize("container", [
    "In The elements of statistical learning (pp. 337-387). ",
    "In: The Elements of Statistical Learning. ",
])
def test_the_books_title_ending_at_a_boundary_is_the_container(container):
    result = _resolve(f"{_HEAD}{container}Springer New York. {_DOI}")

    assert result["reference_status_tag"] == _YELLOW


@pytest.mark.parametrize("year", [1985, 2031])
def test_cited_year_that_is_no_publication_year_of_the_book_is_not_yellow(year):
    head = _HEAD.replace("(2009)", f"({year})")

    assert _is_unverified(_resolve(f"{head}{_BOOK}Springer New York. {_DOI}"))


@pytest.mark.parametrize("tail, ended", [
    (" (pp. 1-9). Springer", True),
    (". Springer", True),
    (", 2nd ed.", True),
    ("; 2009", True),
    ("", True),
    (": Data mining, inference, and prediction (pp. 1-9)", True),
    (": a primer", False),
    (" with Python", False),
    (" - Springer", False),
])
def test_container_title_must_end_at_a_boundary_or_before_the_records_own_subtitle(tail, ended):
    from core.resolve.adjudication_book_membership import _container_spans

    raw = f"Boosting. In The Elements of Statistical Learning{tail}"
    spans = _container_spans(
        raw, "The Elements of Statistical Learning", ["Data Mining, Inference, and Prediction"], "Boosting",
    )

    assert bool(spans) is ended


def test_membership_chapter_upgraded_to_verified_by_the_admission_refine_still_ends_yellow(monkeypatch):
    from core.resolve import resolve_finalize as reference_status

    original_tag = reference_status._reference_status_tag
    original_refine = reference_status._refine_reference_status_after_admission
    refined: list[str] = []

    def weakly_verified(*args):
        tag, risk, reason = original_tag(*args)
        return ("weakly_verified", risk, reason) if tag == "verified" else (tag, risk, reason)

    def refine(tag, tag_reason, *, status, identity_state):
        out = original_refine(tag, tag_reason, status=status, identity_state=identity_state)
        refined.append(out[0])
        return out

    monkeypatch.setattr(reference_status, "_reference_status_tag", weakly_verified)
    monkeypatch.setattr(reference_status, "_refine_reference_status_after_admission", refine)
    result = _resolve(f"{_HEAD}{_BOOK}Springer New York. {_DOI}")

    # The refine alone would turn the weak tag into plain "verified" (green).
    assert refined == ["verified"]
    assert result["reference_status_tag"] == _YELLOW
    assert result["fabrication_risk"] == "medium"
    assert not _accused(result)


def test_membership_fails_closed_when_the_equivalence_data_cannot_be_loaded(monkeypatch):
    from core.resolve import publisher_equivalence

    def broken():
        raise publisher_equivalence.PublisherEquivalenceError("malformed")

    monkeypatch.setattr(publisher_equivalence, "_default_groups", broken)
    with pytest.raises(publisher_equivalence.PublisherEquivalenceError):
        _resolve(f"{_HEAD}{_BOOK}Springer. {_DOI}")


# Forms that must never prove membership.
_IN_BOOK = "In The elements of statistical learning (pp. 337-387). "


@pytest.mark.parametrize("raw", [
    # An ISBN the reader cannot use is never "no ISBN printed".
    f"{_HEAD}{_IN_BOOK}Springer New York. ISBN 978\u20130\u201319\u2013852663\u20136. {_DOI}",
    f"{_HEAD}{_IN_BOOK}Springer New York. ISBN (Print) 0 19 852663 6. {_DOI}",
    f"{_HEAD}{_IN_BOOK}Springer New York. ISBN unknown. {_DOI}",
    f"{_HEAD}{_IN_BOOK}ISBN 978-0-387-84857-01. {_DOI}",
    # The DOI split by a space is not a printed ISBN of the book.
    f"{_HEAD}{_IN_BOOK}https://doi.org/10.1007/ 978-0-387-84858-7",
    # A longer title that only contains the book's title is another book.
    f"{_HEAD}In A student companion to the elements of statistical learning (pp. 1-9). "
    f"Springer New York. {_DOI}",
    f"{_HEAD}In Advanced data science handbook (pp. 1-9). Sequel to The elements of "
    f"statistical learning. Springer New York. {_DOI}",
    # An editor named like the publisher is a person, not the imprint.
    f"{_HEAD}In B. Springer (Ed.), The elements of statistical learning (pp. 337-387). {_DOI}",
    f"{_HEAD}{_IN_BOOK}Edited by R. Springer. {_DOI}",
])
def test_unusable_isbn_foreign_container_or_person_never_proves_membership(raw):
    assert _is_unverified(_resolve(raw))


@pytest.mark.parametrize("raw", [
    f"{_HEAD}In R. Smith (Ed.), The elements of statistical learning (pp. 337-387). Springer. {_DOI}",
    f"{_HEAD}In: Smith, R. (ed.) The elements of statistical learning. New York: Springer, "
    f"pp. 337-387. {_DOI}",
    "Hastie T, Tibshirani R, Friedman J. Boosting and additive trees. In: Smith R, editor. "
    f"The elements of statistical learning. New York: Springer; 2009. p. 337-87. {_DOI}",
    f"{_HEAD}{_IN_BOOK}Springer New York. ISBN 978\u20130\u2013387\u201384857\u20130. {_DOI}",
])
def test_editor_groups_and_typographic_isbn_dashes_still_prove_membership(raw):
    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW


@pytest.mark.parametrize("raw", [
    # MLA: the container follows the quoted chapter title, with no "In".
    'Hastie, Trevor, et al. "Boosting and Additive Trees." The Elements of Statistical Learning, '
    f"Springer, 2009, pp. 337-87. {_DOI}",
    # Chicago author-date.
    'Hastie, Trevor, Robert Tibshirani, and Jerome Friedman. 2009. "Boosting and Additive Trees." '
    f"In The Elements of Statistical Learning, 337-87. New York: Springer. {_DOI}",
])
def test_quoted_chapter_title_with_its_books_doi_is_yellow_never_green(raw):
    # Before the quoted-chapter reader the MLA entry parsed with no title and the
    # book's record closed it as a titleless citation: a green false full match.
    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW


# More forms that must never prove membership.
@pytest.mark.parametrize("raw", [
    # A legal form not listed in the equivalence data is another name.
    f"{_HEAD}{_IN_BOOK}Springer GmbH. {_DOI}",
    f"{_HEAD}{_IN_BOOK}Springer Co. {_DOI}",
    # An editor inside the imprint is a person, not the publisher.
    f"{_HEAD}In The elements of statistical learning (eds. Jones, Springer), pp. 337-387. {_DOI}",
    f"{_HEAD}{_IN_BOOK}Edited by Jones, Springer. {_DOI}",
    # The container is "Companion volume", not the book: no name-shaped editor group.
    f"{_HEAD}In Companion volume, ed. The elements of statistical learning. Springer. {_DOI}",
    f"{_HEAD}In Methods, 2nd ed. The elements of statistical learning. Springer. {_DOI}",
    # One declared ISBN is the book's, the other is not: no proof.
    f"{_HEAD}{_IN_BOOK}ISBN 978-0-387-84857-0; ISBN 978-3-16-148410-0. {_DOI}",
])
def test_unlisted_legal_form_editor_imprint_or_foreign_isbn_is_no_proof(raw):
    assert _is_unverified(_resolve(raw))


def test_overlong_container_lookbehind_stays_fast():
    import time

    from core.resolve.adjudication_book_membership import _container_spans

    raw = "Boosting. In" + " " * 5000 + "The elements of statistical learning. " * 400
    start = time.perf_counter()
    _container_spans(raw, "The elements of statistical learning", [], "Boosting")
    assert time.perf_counter() - start < 2.0


def test_broken_equivalence_data_fails_even_when_an_isbn_would_settle_membership(monkeypatch):
    from core.resolve import publisher_equivalence

    def broken():
        raise publisher_equivalence.PublisherEquivalenceError("malformed")

    monkeypatch.setattr(publisher_equivalence, "_default_groups", broken)
    with pytest.raises(publisher_equivalence.PublisherEquivalenceError):
        _resolve(f"{_HEAD}{_IN_BOOK}ISBN 978-0-387-84857-0. {_DOI}")


# Further boundaries of membership.
_ESL = "The elements of statistical learning"


@pytest.mark.parametrize("raw", [
    'Hastie, Trevor, Robert Tibshirani, and Jerome Friedman. "Boosting and Additive Trees." '
    f"The Elements of Statistical Learning, edited by Robert Smith, Springer, 2009, pp. 337-387. {_DOI}",
    f"{_HEAD}In R.J. Smith (Ed.), {_ESL} (pp. 337-387). Springer. {_DOI}",
    f"{_HEAD}In L. van der Maaten (Ed.), {_ESL} (pp. 337-387). Springer. {_DOI}",
    f"{_HEAD}In J.-P. Sartre (Ed.), {_ESL} (pp. 337-387). Springer. {_DOI}",
    f"{_HEAD}In R. Smith et al. (Eds.), {_ESL} (pp. 337-387). Springer. {_DOI}",
    "Hastie T, Tibshirani R, Friedman J. Boosting and additive trees. In: de Jong R, editor. "
    f"{_ESL}. New York: Springer; 2009. p. 337-87. {_DOI}",
    'Hastie, Trevor, Robert Tibshirani, and Jerome Friedman. 2009. "Boosting and Additive Trees." '
    f"In The Elements of Statistical Learning, edited by Robert Smith, 337-387. New York: Springer. {_DOI}",
    f"{_HEAD}In {_ESL} (pp. 337-387). Springer, NY. {_DOI}",
])
def test_real_editor_names_and_edited_by_clauses_keep_membership(raw):
    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW


@pytest.mark.parametrize("raw", [
    # A surname-first editor after the container is a person, not the imprint.
    f"{_HEAD}In {_ESL}, eds. Springer, R., and Doe, J. (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}, Springer, R. (ed.), pp. 337-387. {_DOI}",
    f"{_HEAD}In {_ESL}. Ed. Springer, R. (pp. 337-387). {_DOI}",
    # Title-cased free text before an editor mark is no editor group.
    f"{_HEAD}In Companion Volume, ed. {_ESL}. Springer. {_DOI}",
    f"{_HEAD}In Selected Works (Ed.), {_ESL} (pp. 337-387). Springer. {_DOI}",
    # An ambiguous byline no longer drops the title: the invented chapter is not green.
    f'John Smith, Jane Doe. "Invented Chapter of Things." The Elements of Statistical Learning, '
    f"Springer, 2009, pp. 1-9. {_DOI}",
    f'J. Smith, J. Doe. "Invented Chapter of Things." The Elements of Statistical Learning, '
    f"Springer, 2009, pp. 1-9. {_DOI}",
])
def test_surname_first_editor_free_text_group_or_ambiguous_byline_is_no_proof(raw):
    assert _is_unverified(_resolve(raw))


_VANCOUVER_HEAD = "Hastie T, Tibshirani R, Friedman J. Boosting and additive trees. "


@pytest.mark.parametrize("raw", [
    f"{_VANCOUVER_HEAD}In: Smith RJ, editor. {_ESL}. New York: Springer; 2009. p. 337-87. {_DOI}",
    f"{_VANCOUVER_HEAD}In: Smith RJ, Doe AB, editors. {_ESL}. New York: Springer; 2009. p. 337-87. {_DOI}",
    # An edition statement is not an editor label.
    f"{_VANCOUVER_HEAD}In: {_ESL}. 2nd ed. Springer; 2009. p. 337-87. {_DOI}",
    f"{_HEAD}In {_ESL}. 2nd ed. Springer. {_DOI}",
    f"{_HEAD}In {_ESL}. Rev. ed. Springer. {_DOI}",
    f"{_HEAD}In {_ESL} (2nd ed., pp. 337-387). Springer. {_DOI}",
])
def test_vancouver_editors_and_edition_statements_keep_membership(raw):
    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW


@pytest.mark.parametrize("raw", [
    f"{_HEAD}In {_ESL}, Springer, R. and Doe, J. (eds.), pp. 337-387. {_DOI}",
    f"{_HEAD}In {_ESL}, Springer, R. J. & Doe, A. (Eds.), pp. 337-387. {_DOI}",
    f"{_HEAD}In {_ESL}, eds. Doe, Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}, Jones, Springer (eds.), pp. 337-387. {_DOI}",
    # A lone capital in title-cased free text is no initial.
    f"{_HEAD}In Companion Volume A, ed. {_ESL}. Springer. {_DOI}",
    f"{_HEAD}In Selected Works I (Ed.), {_ESL} (pp. 337-387). Springer. {_DOI}",
    # Full-name editor groups cannot be told apart from free text: no proof.
    f"{_HEAD}In Robert Smith (Ed.), {_ESL} (pp. 337-387). Springer. {_DOI}",
])
def test_editor_surnames_and_free_text_groups_are_no_proof(raw):
    assert _is_unverified(_resolve(raw))


_HARVARD_HEAD = "Hastie, T., Tibshirani, R. and Friedman, J. (2009) 'Boosting and additive trees', "


@pytest.mark.parametrize("raw", [
    f"{_HEAD}In {_ESL}, A (ed.), B (ed.), Springer, 2009. {_DOI}",
    f"{_VANCOUVER_HEAD}In: {_ESL}. Jones A (ed.), Smith B (ed.). Springer; 2009. p. 337-87. {_DOI}",
    f"{_VANCOUVER_HEAD}In: Garcia Lopez R, editor. {_ESL}. New York: Springer; 2009. p. 337-87. {_DOI}",
    "Hastie T, Tibshirani R, Friedman J (2009) Boosting and additive trees. In: Smith R, Doe J (eds) "
    f"The Elements of Statistical Learning. Springer, New York, pp 337-387. {_DOI}",
    f"{_HEAD}In {_ESL}. Seventh ed. Springer. {_DOI}",
    f"{_HEAD}In {_ESL}. 2a ed. Springer. {_DOI}",
])
def test_undotted_editor_groups_several_marks_and_edition_words_keep_membership(raw):
    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] == _YELLOW


@pytest.mark.parametrize("raw", [
    # Each mark blanks only its own names: "Roo Springer" is never cut to "Springer".
    f"{_HEAD}In {_ESL}, A (ed.), B (ed.), Roo Springer, 2009. {_DOI}",
    # A number or a name before a comma does not make an editor label an edition.
    f"{_HEAD}In {_ESL}, vol. 2, ed. Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}, 2009, ed. Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}, A. New, eds. Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}. Hrsg. Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}, Jones, Springer (coords.), pp. 337-387. {_DOI}",
    f"{_HEAD}In {_ESL}, Jones, Springer [eds.], pp. 337-387. {_DOI}",
    f"{_HEAD}In {_ESL}, eds. Doe; Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}. Eds.: Jones, Springer (pp. 337-387). {_DOI}",
    f"{_HEAD}In {_ESL}. Ed.: Springer (pp. 337-387). {_DOI}",
])
def test_editor_marks_labels_and_lists_never_prove_the_publisher(raw):
    assert _is_unverified(_resolve(raw))


@pytest.mark.parametrize("raw", [
    # Parse reads no chapter title: the book's record must not verify the part green.
    "Smith, J., Doe, A.: Invented chapter of things, In: The Elements of Statistical Learning, "
    f"R. Smith and J. Doe (Eds.), Springer, New York (2009), pp. 1-9. {_DOI}",
])
def test_entry_printing_the_book_as_container_is_never_green_without_a_title(raw):
    assert default_parse_references(raw)[0]["title"] is None
    assert _is_unverified(_resolve(raw))


def test_entry_printing_the_book_as_container_with_a_chapter_not_in_the_book_is_unverified():
    # Since the A5 title guard Parse reads this chapter title; the book's record proves no part.
    raw = ("Smith, J., Doe, A.: Invented chapter of things. In: The Elements of Statistical Learning, "
           f"R. Smith and J. Doe (Eds.), Springer, New York (2009), pp. 1-9. {_DOI}")
    assert default_parse_references(raw)[0]["title"] == "Invented chapter of things"
    assert _is_unverified(_resolve(raw))


def test_given_first_harvard_chapter_found_in_the_book_is_yellow_never_green():
    # The byline has two readings: Parse keeps the title and leaves the authors out.
    raw = ("Trevor Hastie and Robert Tibshirani (2009) 'Boosting and additive trees', In: Smith, R (ed.) "
           f"The Elements of Statistical Learning. New York: Springer, pp. 337-387. {_DOI}")
    reference = default_parse_references(raw)[0]
    assert reference["title"] == "Boosting and additive trees" and not reference.get("authors")

    assert _resolve(raw)["reference_status_tag"] == _YELLOW


def test_harvard_chapter_by_other_authors_in_the_book_is_unverified():
    raw = ("Smith, J. and Doe, A. (2009) 'Invented chapter of things', In: Smith, R. (ed.) "
           "The Elements of Statistical Learning. doi: 10.1007/978-0-387-84858-7")
    assert default_parse_references(raw)[0]["title"] == "Invented chapter of things"

    assert _is_unverified(_resolve(raw))


def test_the_book_itself_cited_with_its_doi_stays_verified():
    result = _resolve(f"Hastie, T., Tibshirani, R., & Friedman, J. (2009). {_ESL}. Springer. {_DOI}")

    assert result["reference_status_tag"] == "verified"
