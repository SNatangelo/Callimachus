#!/usr/bin/env python3
# tests/test_biblio_entry_join.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A citation and the reference it names, kept apart by the parser.

Every failure here has the same shape and the same silence: the paper cites a work,
the bibliography carries it, and the two never meet.  No fabrication, so nothing
alarming; just an orphan the author cannot act on ("it IS in my bibliography") and a
reference reported as cited by nobody.  Both halves of one wound.

They meet only if the two sides agree on what they are reading:

  * what a YEAR is — the bibliography read 19xx and 20xx and nothing else, so an entry
    dated 1875 carried no year at all, was taken for the wrapped tail of the entry
    above it, and was folded back into it.  The work then existed nowhere.

  * what a NAME is — an accent is not a different name.  Papers disagree with
    themselves about them, in both directions.

  * where an ENTRY BEGINS — a CSE author list wraps wherever the column ends, even
    between a surname and its own initials, and the line that continues it carries the
    year: the very shape of a start.

  * WHICH WORD of a name keys it — and here they cannot be made to agree, because
    nothing in "Donna Haraway" says which word is the surname.  So the citation stops
    insisting and offers what its author's name could be filed under; the bibliography,
    which alone knows, decides.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import authoryear as ay
from core.parse import parsing_common as pc


class TestTheBibliographyKnowsOlderCenturies(unittest.TestCase):
    """"(Blackwell 1875)" — the citation saw the year; the entry did not."""

    BIBLIO = (
        "Blackburn DG. 2015. Evolution of vertebrate viviparity and specializations "
        "for fetal nutrition. J Morphol 276:961–90.\n"
        "Blackwell A. 1875. The sexes throughout nature. New York (NY): GP Putnam's Sons.\n"
        "Bondar A. 2019. A third entry, so the list is a list.\n"
    )

    def test_a_nineteenth_century_entry_is_a_reference_of_its_own(self):
        refs = pc._split_authoryear_references(self.BIBLIO)
        keys = [ay.entry_key(r)[:2] for r in refs]
        self.assertIn(("blackwell", 1875), keys)
        # And it did not take Blackburn down with it: swallowed, the two were one.
        self.assertIn(("blackburn", 2015), keys)

    def test_the_two_sides_read_the_same_years(self):
        # Whatever the in-text side calls a year, the bibliography must too — the join
        # is on (surname, year), and a year only one side can see joins nothing.
        for y in ("1875", "1543", "1953", "2024"):
            with self.subTest(year=y):
                self.assertTrue(re.fullmatch(ay.YEAR, y), f"in-text rejects {y}")
                self.assertTrue(re.fullmatch(pc._AY_YEAR, y), f"bibliography rejects {y}")

    def test_reference_publication_year_uses_the_shared_supported_centuries(self):
        for year in (1500, 1700, 1800, 1899, 1900, 2024, 2099):
            raw = (
                f"Example, A. ({year}). A synthetic monograph. "
                "London: Example Press."
            )
            with self.subTest(year=year):
                self.assertEqual(pc._make_reference(1, raw)["year"], year)

    def test_structured_publication_year_shapes_use_the_shared_range(self):
        cases = (
            ("Example, A. 1700; A synthetic monograph. London: Example Press.", 1700),
            ("Example, A. A synthetic work. Journal 1800, volume 2.", 1800),
        )
        for raw, year in cases:
            with self.subTest(raw=raw):
                self.assertEqual(pc._make_reference(1, raw)["year"], year)

    def test_year_suffix_remains_author_year_metadata(self):
        raw = "Example, A. (1875a). A synthetic monograph. London: Example Press."
        self.assertEqual(pc._make_reference(1, raw)["year"], 1875)
        self.assertEqual(ay.entry_key(raw), ("example", 1875, "a"))

    def test_historical_years_are_selected_by_publication_role(self):
        cases = (
            ("Example, A. (1800). A synthetic monograph. London: Example Press.", 1800),
            ("Example, A. A synthetic monograph. London: Example Press, 1800.", 1800),
            ("Example A. A synthetic study. Journal of Examples. 1800;12:10-20.", 1800),
            ("Example, A. A synthetic study. Journal of Examples 12:1700-1710.", None),
            ("Example, A. A synthetic study. Journal of Examples, pp. 1700-1710.", None),
            ("Example, A. A synthetic study. Journal of Examples, volume 1700, pp. 10-20.", None),
            ("Example, A. A synthetic study. Journal of Examples, issue 1700, pp. 10-20.", None),
            ("Example, A. A synthetic study. Journal of Examples. doi:10.1234/1700.", None),
            ("Example, A. A synthetic study. https://example.org/1700/item", None),
            ("Example, A. A study of events in 1800. Journal of Examples. 2024;12:10-20.", 2024),
        )
        for raw, expected_year in cases:
            with self.subTest(raw=raw):
                self.assertEqual(pc._make_reference(1, raw)["year"], expected_year)

    def test_arxiv_numeric_prefix_is_not_a_publication_year(self):
        no_date = "Example, A. arXiv:1700.12345. A synthetic study."
        # Keep the actual publication date directly before its title; the arXiv
        # identifier follows the title and remains a separate year-shaped token.
        with_date = "Example, A. (1883). A synthetic study. arXiv:1700.12345."
        self.assertIsNone(pc._make_reference(1, no_date)["year"])
        self.assertEqual(pc._make_reference(1, with_date)["year"], 1883)

    def test_historical_number_inside_title_is_not_a_publication_year(self):
        raw = "Example, A. A study of events in 1800. Journal of Examples."
        self.assertIsNone(pc._make_reference(1, raw)["year"])

    def test_identifiers_and_locator_labels_before_the_title_are_not_dates(self):
        cases = (
            "Example, A. doi:10.1234/abc.1700. A synthetic study.",
            "Example, A. https://example.org/abc.1700. A synthetic study.",
            "Example, A. pp. 1700. A synthetic study.",
            "Example, A. volume 1700. A synthetic study.",
            "Example, A. issue 1700. A synthetic study.",
            "Example A. Study 1800. Journal of Examples 12:10-20.",
        )
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertIsNone(pc._make_reference(1, raw)["year"])

    def test_attached_journal_year_volume_tuple_requires_a_unique_prior_title(self):
        raw = "Example A. A synthetic study. Journal of Examples 1800;12:10-20."
        self.assertEqual(pc._literal_title_span(raw, "A synthetic study"), (11, 28))
        self.assertEqual(pc._make_reference(1, raw)["year"], 1800)

    def test_source_bound_historical_date_precedes_identifier_years(self):
        cases = (
            "Example, A. (1883). A synthetic monograph. London: Example Press. "
            "doi:10.1234/2024.",
            "Example, A. (1883). A synthetic monograph. London: Example Press. "
            "https://example.org/2024",
            "Example, A. (1883). A synthetic study of 2024. London: Example Press.",
        )
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(pc._make_reference(1, raw)["year"], 1883)

    def test_modern_structured_publication_year_keeps_its_precedence(self):
        raw = (
            "Example, A. (1883). A synthetic study. Journal of Examples. "
            "2024;12:10-20."
        )
        self.assertEqual(pc._make_reference(1, raw)["year"], 2024)


class TestAnAccentIsNotADifferentName(unittest.TestCase):
    """The paper slips in both directions, and neither slip is the reader's problem."""

    def test_the_citation_drops_the_accent_the_entry_keeps(self):
        entry = ay.entry_key("Dyková I, Lom J. 2023. A note on microsporidia.")[0]
        cite = ay.find_intext("This was shown before (Dykova and Lom 2023).")[0]["surname"]
        self.assertEqual(entry, cite)

    def test_the_citation_keeps_the_accent_the_entry_drops(self):
        entry = ay.entry_key("Tang-Martinez Z. 2005. Bateman's principles.")[0]
        cite = ay.find_intext("Tang-Martínez (2005) reviewed the evidence.")[0]["surname"]
        self.assertEqual(entry, cite)

    def test_two_names_that_differ_by_more_than_an_accent_stay_apart(self):
        # Folding may only ever merge keys.  It must not reach past the accents and
        # start merging names that are simply different.
        self.assertNotEqual(ay._surname_key("Müller"), ay._surname_key("Mahler"))
        self.assertEqual(ay._surname_key("Zaviačič"), ay._surname_key("Zaviacic"))


class TestAWrappedAuthorListIsStillOneEntry(unittest.TestCase):
    """Where the column breaks is not where the reference begins."""

    # The break falls between the surname "Santos" and its own initials "AMC".  The
    # line below carries the year, so it reads as an entry start: the reference is cut
    # through its author list, the tail becomes a work by "AMC" that nobody cited, and
    # the head — now yearless — glues itself to Green's entry above.
    LINES = [
        "Green KK, Madjidian JA. 2011. Active males, reactive females: stereotypic",
        "sex roles in sexual conflict research? Anim Behav 81:901–7.",
        "Guedes P, Alves-Martins F, Arribas JM, Chatterjee S, Santos",
        "AMC, Lewin A, Bako L, Webala PW, Correia RA, Rocha R",
        "et al. 2023. Eponyms have no place in 21st-century biological",
        "nomenclature. Nat Ecol Evol 7:1157–60.",
        "Lachance M-A, Burke C, Nygard K, Courchesne M, Timoshenko",
        "AV. 2024. Yeast sexes: mating types do not determine the sexes",
        "in Metschnikowia species. FEMS Yeast Res 24:foae014.",
    ]

    def test_the_reference_begins_where_its_author_is_named(self):
        self.assertEqual(sorted(pc._authoryear_entry_starts(self.LINES)), [0, 2, 6])

    def test_no_reference_opens_with_its_author_s_initials(self):
        self.assertTrue(pc._continues_author_list("AMC, Lewin A, Bako L,", "… Chatterjee S, Santos"))
        self.assertTrue(pc._continues_author_list("AV. 2024. Yeast sexes: mating", "… M, Timoshenko"))

    def test_an_acronym_can_still_be_an_author_in_its_own_right(self):
        # "WHO. 2024. …" opens with a bare cluster of capitals too.  What tells it from
        # a continuation is the line ABOVE: an entry that closed, not a list left open.
        self.assertFalse(pc._continues_author_list(
            "WHO. 2024. World report on hearing.",
            "in Metschnikowia species. FEMS Yeast Res 24:foae014."))

    def test_a_compound_forename_keeps_its_hyphen_in_the_initials(self):
        # Marc-André is "M-A".  Read as no initial at all, "Lachance M-A, Burke C, …"
        # opens nothing and files itself, if it ever does, under "m-a".
        self.assertTrue(pc._looks_authoryear_ref_start(
            "Lachance M-A, Burke C, Nygard K. 2024. Yeast sexes."))
        self.assertEqual(
            ay.entry_key("Lachance M-A, Burke C, Nygard K. 2024. Yeast sexes.")[0],
            "lachance")


class TestSplitSurnameInitialYearEntry(unittest.TestCase):
    """A preserved ICAE layout splits one author-date entry across three lines."""

    LINES = [
        "Lawrence A, Bendixen M. 1992. Prior work without terminal punctuation",
        "Lund",
        "N.",
        "2024. Slate values in animal research.",
        "Zaviačić M. 1999. The human female prostate.",
        "Smith J. 2023. One.",
        "Jones K. 2022. Two.",
        "Brown R. 2021. Three.",
    ]

    def test_split_surname_initial_year_opens_its_own_reference(self):
        starts = pc._authoryear_entry_starts(self.LINES)
        self.assertIn(1, starts)
        refs = pc._split_authoryear_references("\n".join(self.LINES))
        self.assertEqual(len(refs), 6)
        self.assertIn("Lawrence A, Bendixen M. 1992.", refs[0])
        self.assertNotIn("Slate", refs[0])
        self.assertIn("Lund N. 2024. Slate", refs[1])
        self.assertNotIn("10.1590", refs[1])
        self.assertEqual(ay.entry_key(refs[2])[:2], ("zaviacic", 1999))

    def test_requires_the_exact_three_line_shape(self):
        self.assertFalse(pc._split_surname_initial_year_start(
            "Lund", "N.", "Notes from the study."))
        self.assertFalse(pc._split_surname_initial_year_start(
            "Lund and Roe", "N.", "2024. Slate values."))
        self.assertFalse(pc._split_surname_initial_year_start(
            "Lund", "N.", "2024.Slate values."))

    def test_split_name_continues_a_hanging_coauthor_list(self):
        lines = [
            "Lawrence A, Bendixen M,", "Lund", "N.",
            "2024. Collaborative values in animal research.",
            "Zaviačić M. 1999. The human female prostate.",
            "Smith J. 2023. One.", "Jones K. 2022. Two.", "Brown R. 2021. Three.",
        ]
        refs = pc._split_authoryear_references("\n".join(lines))
        self.assertEqual(len(refs), 5)
        self.assertTrue(refs[0].startswith("Lawrence A, Bendixen M, Lund N. 2024."))


class TestWhichWordOfANameKeysIt(unittest.TestCase):
    """The two sides pick different words, and neither is wrong."""

    def _index(self, *entries):
        refs = []
        for e in entries:
            sur, year, suf = ay.entry_key(e)
            refs.append({"id": e[:12], "raw_entry": e,
                         "ay_surname": sur, "ay_year": year, "ay_suffix": suf})
        return ay.build_index(refs)

    def test_the_forename_the_prose_opens_with_is_not_the_key(self):
        # "Donna Haraway's (1989)" reads as a name of two words and keys on the first.
        # The entry keys on the surname.  The work is cited, it is in the bibliography,
        # and the report says the claim rests on a source that is not there.
        by_sy = self._index("Haraway D. 1989. Primate visions. Oxfordshire: Routledge.")
        cite = ay.find_intext("Donna Haraway's (1989) Primate Visions exposed how …")[0]
        self.assertEqual(cite["surname"], "donna")
        self.assertEqual(ay.match(cite, by_sy)[0], "unique")

    def test_an_organisation_that_names_itself_twice(self):
        # "(ACOG: American College of Obstetrics and Gynecology 2018)" — the citation
        # keys on a word out of the middle of the expansion, the entry on the acronym.
        by_sy = self._index(
            "ACOG: American College of Obstetrics and Gynecology. 2018. ACOG practice "
            "bulletin no. 200: early pregnancy loss. Obstet Gynecol 132:e197–207.")
        cite = ay.find_intext(
            "Most are lost before 13 weeks (ACOG: American College of Obstetrics and "
            "Gynecology 2018).")[0]
        self.assertEqual(ay.match(cite, by_sy)[0], "unique")

    def test_a_surname_of_several_words(self):
        by_sy = self._index(
            "Erik F Tjong Kim Sang and Fien De Meulder. 2003. Introduction to the "
            "CoNLL-2003 shared task. In NAACL.")
        cite = ay.find_intext(
            "…the NER task (Tjong Kim Sang and De Meulder, 2003).")[0]
        self.assertEqual(ay.match(cite, by_sy)[0], "unique")

    def test_a_second_author_is_not_another_word_of_the_first_one_s_name(self):
        # THE bound, and the whole safety of this.  "(Jones and Miller 2019)" names two
        # authors; a Miller 2019 in the bibliography is not licence to hang a claim
        # about Jones on it.  With Jones absent, the citation stays the orphan it is.
        by_sy = self._index("Miller, A. 2019. Something else entirely. Oxford: OUP.")
        cite = ay.find_intext("This was claimed before (Jones and Miller 2019).")[0]
        self.assertEqual(cite["own_name_keys"], [])
        self.assertEqual(ay.match(cite, by_sy)[0], "orphan")

    def test_a_citation_that_already_matched_is_never_re_pointed(self):
        # The other words are asked only where the work was already lost.  A key that
        # answers is the answer, even if another word of the name answers too.
        by_sy = self._index(
            "Donna, R. 1989. A work by someone whose surname is Donna.",
            "Haraway D. 1989. Primate visions. Oxfordshire: Routledge.")
        cite = ay.find_intext("Donna Haraway's (1989) Primate Visions …")[0]
        kind, ref = ay.match(cite, by_sy)
        self.assertEqual(kind, "unique")
        self.assertTrue(ref["raw_entry"].startswith("Donna, R."))

    def test_two_answers_are_not_a_reason_to_pick_one(self):
        by_sy = self._index(
            "Haraway D. 1989. Primate visions. Oxfordshire: Routledge.",
            "Donna V. 1989. A different work by a different person.")
        cite = ay.find_intext("Marion Donna Haraway's (1989) work …")[0]
        # keyed on "marion", which nothing carries; both "donna" and "haraway" answer.
        self.assertEqual(cite["surname"], "marion")
        kind, cands = ay.match(cite, by_sy)
        self.assertEqual(kind, "ambiguous")
        self.assertEqual(len(cands), 2)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
