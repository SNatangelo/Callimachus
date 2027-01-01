#!/usr/bin/env python3
# tests/test_a1_followup_reverse.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A1 follow-up: the bibliography-driven reverse pass (stop-name surnames, reprint years),
the buried-entry guard, narrative MLA page citations and acronym author runs."""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import authoryear as ay
from core.parse.authoryear_reverse import find_intext_reverse
from core.parse.authoryear_split import _split_authoryear_references
from core.parse.citation_schemes import _buried_reference as br
from core.parse.citation_schemes import mla
from core.parse.parsing_common import _make_reference


def _refs(*entries):
    refs = []
    for n, raw in enumerate(entries, 1):
        ref = _make_reference(n, raw)
        surname, year, suffix = ay.entry_key(raw)
        ref.update(id=f"r{n}", ay_surname=surname, ay_year=year, ay_suffix=suffix or "")
        refs.append(ref)
    return refs


_MAY = "May, R. (1976). Simple mathematical models with very complicated dynamics. Nature, 261, 459-467."


def _hits(sentence, *entries):
    return [h["marker_raw"] for h in find_intext_reverse(sentence, _refs(*(entries or (_MAY,))))]


class TestMonthNamedSurname(unittest.TestCase):
    def test_by_a_month_is_a_date(self):
        self.assertEqual(_hits("Enrolment was complete by May (1976) in all centres."), [])

    def test_by_after_a_reporting_verb_is_an_author(self):
        for s in ("As shown by May (1976) the map is chaotic.",
                  "This was proposed by May (1976).",
                  "It was first described by May (1976)."):
            self.assertEqual(_hits(s), ["May (1976)"], s)

    def test_narrative_name_still_binds(self):
        self.assertEqual(_hits("May (1976) argued that the map is chaotic."), ["May (1976)"])

    def test_month_coordinated_with_a_month_is_a_date(self):
        self.assertEqual(_hits("In March (2018) and May (1976) the trial recruited."), [])
        self.assertEqual(_hits("In March and May (1976) the trial recruited."), [])

    def test_control_cite_coordinated_with_a_cite_binds(self):
        hits = _hits("Jones (2018) and May (1976) showed it.",
                     "Jones, A. (2018). Title. J Test, 1, 1-2.", _MAY)
        self.assertIn("May (1976)", hits)

    def test_bare_also_is_not_a_signal(self):
        self.assertEqual(_hits("The trial ran (also May, 1976)."), [])

    def test_see_also_and_plain_parenthetical_bind(self):
        self.assertEqual(_hits("It grows (see also May, 1976)."), ["May, 1976"])
        self.assertEqual(_hits("It grows (May, 1976)."), ["May, 1976"])

    def test_no_comma_parenthetical_is_left_unread(self):
        # "(May 1976)" cannot be told from a date ("ended (May 1976)"), so it is not bound.
        self.assertEqual(_hits("The trial ended (May 1976)."), [])
        self.assertEqual(_hits("It was recorded in (May 1976)."), [])

    def test_of_and_for_after_a_work_noun_cite_the_work(self):
        self.assertEqual(_hits("This extends the model of May (1976)."), ["May (1976)"])
        self.assertEqual(_hits("This follows the theory for May (1976)."), ["May (1976)"])

    def test_of_and_for_in_a_date_stay_dates(self):
        for s in ("Recruitment closed at the end of May (1976).",
                  "It began at the beginning of May (1976).",
                  "The trial ran for May (1976) only."):
            self.assertEqual(_hits(s), [], s)


class TestUnreadStopNameIsRecorded(unittest.TestCase):
    """A stop-name entry's surname and year left unread is recorded, never dropped."""

    def _unread(self, sentence):
        return [u["marker_raw"] for u in ay.unread_stop_name_years(sentence, _refs(_MAY))]

    def test_no_comma_parenthetical_and_deadline_are_recorded(self):
        self.assertEqual(self._unread("The trial ended (May 1976)."), ["(May 1976)"])
        self.assertEqual(self._unread("Enrolment was complete by May (1976) in all centres."),
                         ["May (1976)"])

    def test_read_citations_and_other_years_are_not_recorded(self):
        for s in ("May (1976) argued that the map is chaotic.", "It grows (May, 1976).",
                  "The trial ended (May 1977).", "Recruitment began in June 1976."):
            self.assertEqual(self._unread(s), [], s)

    def test_build_records_the_unread_mention_as_suppressed(self):
        from core.parse.citation_schemes import author_year as ay_scheme
        refs = _refs(_MAY, "Smith, J. (2019). Title. Journal of Tests, 1(1), 1-2.")
        sents = ["The trial ended (May 1976) after accrual (Smith, 2019)."]
        claims, citations, _rows, debug = ay_scheme.build(sents, refs, 1, "m1")
        self.assertEqual([c.get("ref_number") for c in citations], [2])
        recorded = [s for s in debug["suppressed_markers"]
                    if s["reason"] == "stop_name_read_as_date"]
        self.assertEqual([(s["marker_raw"], s["ref_numbers"]) for s in recorded],
                         [("(May 1976)", [1])])


class TestReprintYearInBrackets(unittest.TestCase):
    _SCHMITT = "Schmitt, C. [1920] 2005. Political theology. MIT Press."

    def test_year_with_original_year_closes_a_gapped_citation(self):
        self.assertEqual(
            len(_hits("Schmitt famously put it (2005 [1920]) that way.", self._SCHMITT)), 1)
        self.assertEqual(
            len(_hits("Schmitt famously put it (1920 [2005]) that way.", self._SCHMITT)), 1)

    def test_control_year_update_is_still_prose(self):
        self.assertEqual(
            _hits("Schmitt famously put it (2005 update) that way.", self._SCHMITT), [])

    def test_stop_name_narrative_accepts_the_bracketed_year(self):
        entry = "May, R. [1951] 1976. Models. Nature, 1, 1-2."
        self.assertEqual(len(_hits("May (1976 [1951]) argued it.", entry)), 1)


def _buried(tail, surname, year):
    host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, 2020. " + tail)[0]
    _ref, m = br._find_buried_reference([host], surname, year)
    return None if m is None else m.group(1)


class TestBuriedEntryGuard(unittest.TestCase):
    def test_lowercase_title_is_accepted(self):
        self.assertIn("a study of things",
                      _buried("Smith J. a study of things. J Test 2001", "smith", 2001))

    def test_foreign_author_joins_are_accepted(self):
        self.assertIsNotNone(_buried("Rossi, A. e Bianchi, B. (2019). Titolo. Rivista 3, 1-9.", "bianchi", 2019))
        self.assertIsNotNone(_buried("García, J. y López, M. (2018). Un estudio. Revista 2, 3-9.", "lopez", 2018))
        self.assertIsNotNone(_buried("Müller, K. und Schmidt, P. (2017). Eine Studie. Z 4, 1-9.", "schmidt", 2017))

    def test_accented_first_author_is_found_by_its_folded_key(self):
        self.assertIsNotNone(_buried("García, J. y López, M. (2018). Un estudio. Revista 2, 3-9.", "garcia", 2018))

    def test_prose_with_e_or_y_is_not_an_entry(self):
        self.assertIsNone(_buried("Notes e comments on Fakeman (2019) on mortality. J Test 2019.", "fakeman", 2019))
        self.assertIsNone(_buried("Dogs y gatos by Fakeman (2019) on mortality.", "fakeman", 2019))
        self.assertIsNone(_buried("Reply to Fakeman (2019) on mortality.", "fakeman", 2019))

    def test_buried_entry_keeps_its_tail(self):
        host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, 2020. "
                     "Rossi, A. e Bianchi, B. (2019). Titolo del lavoro. Rivista 3, 1-9.")[0]
        refs = [host]
        recovered = br._rescue_missegmented_sources(
            ["Lo studio (Rossi, 2019)."], refs, {}, "m1", ay)
        self.assertEqual(len(recovered), 1)
        self.assertIn("Titolo del lavoro", refs[1]["raw_entry"])
    def test_apa_buried_entry_ends_before_the_next_entry(self):
        host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, "
                     "2020. Host, A. Some title. J Test 2018. Fakeman, B. (2019). Title two. "
                     "Journal 2, 3-4. Other, C. (2020). Third title. Journal 5, 1200-1234.")[0]
        refs = [host]
        recovered = br._rescue_missegmented_sources(
            ["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
        self.assertEqual(len(recovered), 1)
        self.assertIn("Title two", refs[1]["raw_entry"])
        self.assertIn("Journal 2, 3-4.", refs[1]["raw_entry"])
        self.assertNotIn("Other, C.", refs[1]["raw_entry"])

    def test_author_year_style_buried_entry_keeps_its_title_up_to_the_next_entry(self):
        host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, "
                     "2020. Fakeman B. 2019. Title two here and there. Journal 2, 3-4. "
                     "Other C. 2020. Third title. Journal 5, 1200-1234.")[0]
        refs = [host]
        recovered = br._rescue_missegmented_sources(
            ["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
        self.assertEqual(len(recovered), 1)
        self.assertIn("Title two here and there", refs[1]["raw_entry"])
        self.assertNotIn("Other C.", refs[1]["raw_entry"])

    def test_control_sentence_break_inside_the_title_is_not_a_boundary(self):
        host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, "
                     "2020. Fakeman, B. (2019). Title one. Second part of it. Journal 2, 3-4.")[0]
        refs = [host]
        br._rescue_missegmented_sources(
            ["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
        self.assertIn("Second part of it", refs[1]["raw_entry"])

    def test_m1_journal_abbreviation_with_an_initial_is_not_the_next_entry(self):
        host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, "
                     "2020. Fakeman, B. (2019). Title two. J Mach Learn Res 2019. "
                     "Other, C. (2020). Third title. Journal 5, 1200-1234.")[0]
        refs = [host]
        br._rescue_missegmented_sources(
            ["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
        self.assertIn("J Mach Learn Res 2019.", refs[1]["raw_entry"])
        self.assertNotIn("Other, C.", refs[1]["raw_entry"])

    def test_b2_journal_title_with_an_initial_is_not_the_next_entry(self):
        for journal in ("Br J Cancer 2019.", "N Engl J Med 2019.", "Proc Natl Acad Sci U S A 2019."):
            with self.subTest(journal=journal):
                host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, "
                             "2020. Fakeman B. 2019. Title two. " + journal + " Other C. 2021. "
                             "Third. Journal 5:1-9.")[0]
                refs = [host]
                br._rescue_missegmented_sources(["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
                self.assertIn(journal, refs[1]["raw_entry"])
                self.assertNotIn("Other C.", refs[1]["raw_entry"])

    def test_b2_dotted_initials_then_surname_then_year_is_the_next_entry(self):
        host = _refs("Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, "
                     "2020. Fakeman, B. (2019). Title two. Journal 2, 3-4. "
                     "J. Smith 2020. Third title. Journal 5, 1-9.")[0]
        refs = [host]
        br._rescue_missegmented_sources(["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
        self.assertNotIn("J. Smith", refs[1]["raw_entry"])
        self.assertIn("Journal 2, 3-4.", refs[1]["raw_entry"])

    _HOST = "Brown, A. (2020). Response rates. Journal of Tests 12 (3): 45-67, 2020. "
    _H = "Host A. 2018. Earlier work. Journal of Tests 2020. Fakeman B. 2019. Title two. "

    def _buried_entry(self, tail):
        refs = [_refs(self._HOST + self._H + tail)[0]]
        br._rescue_missegmented_sources(["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
        return refs[1]["raw_entry"]

    def test_f6_two_capital_initials_open_the_next_entry(self):
        entry = self._buried_entry("Journal 2:3-4. Smith JK, Lee M. 2021. Third. Journal 5:1-9.")
        self.assertTrue(entry.endswith("Journal 2:3-4."), entry)

    def test_f6_journal_with_a_dotted_initial_stays_inside_the_entry(self):
        for journal in ("J. Finance 2019.", "J. Virol 2019."):
            with self.subTest(journal=journal):
                entry = self._buried_entry(journal + " Other C. 2021. Third. Journal 5:1-9.")
                self.assertTrue(entry.endswith(journal), entry)

    def test_f6_journal_ending_in_j_stays_inside_the_entry(self):
        for journal in ("Eur Heart J 2019.", "Am Heart J. 2019."):
            with self.subTest(journal=journal):
                entry = self._buried_entry(journal + " Other C. 2021. Third. Journal 5:1-9.")
                self.assertTrue(entry.endswith(journal), entry)

    def test_compound_surname_ending_in_j_opens_the_next_entry(self):
        for tail in ("Van Dijk J 2021. Third. Journal 5:1-9.",
                     "Van Dijk, J. 2021. Third. Journal 5:1-9.",
                     "Garcia Lopez, J. 2021. Third. Journal 5:1-9."):
            with self.subTest(tail=tail):
                entry = self._buried_entry("Journal 2:3-4. " + tail)
                self.assertTrue(entry.endswith("Journal 2:3-4."), entry)

    def test_f6_dotted_initials_with_several_authors_start_a_new_entry(self):
        for tail in ("J. R. Smith and K. Lee. 2020. Third title. Journal 5, 1-9.",
                     "A. B. Smith 2021. Third. Journal 5:1-9."):
            with self.subTest(tail=tail):
                entry = self._buried_entry("Journal 2:3-4. " + tail)
                self.assertTrue(entry.endswith("Journal 2:3-4."), entry)


    def test_round5_venue_line_followed_by_another_entry_stays_inside_the_entry(self):
        for venue in ("PLoS ONE 2019.", "Lancet HIV 2019.", "Oxford UP, 2019.", "Cancer UK 2019.",
                      "U.S. Census Bureau 2019.", "Phys Rev B 2019.", "Nucl Phys B 2019."):
            with self.subTest(venue=venue):
                entry = self._buried_entry(venue + " Other C. 2021. Third. Journal 5:1-9.")
                self.assertTrue(entry.endswith(venue), entry)

    def test_round5_venue_line_after_a_comma_style_head_stays_inside_the_entry(self):
        for venue in ("PLoS ONE 2019.", "J. Finance 2019.", "Phys Rev B 2019."):
            with self.subTest(venue=venue):
                refs = [_refs(self._HOST + "Host, A. (2018). Earlier work. Journal of Tests 2020. "
                              "Fakeman, B. (2019). Title two. " + venue
                              + " Other, C. (2021). Third. Journal 5, 1-9.")[0]]
                br._rescue_missegmented_sources(["Mortality fell (Fakeman, 2019)."], refs, {}, "m1", ay)
                self.assertTrue(refs[1]["raw_entry"].endswith(venue), refs[1]["raw_entry"])

    def test_round5_author_block_followed_by_a_title_cuts_the_entry(self):
        for tail in ("Garcia Lopez J 2021. Third. Journal 5:1-9.",
                     "Lloyd George J, Lee M. 2021. Third. Journal 5:1-9.",
                     "J. Smith 2021. Third. Journal 5:1-9."):
            with self.subTest(tail=tail):
                entry = self._buried_entry("Journal 2:3-4. " + tail)
                self.assertTrue(entry.endswith("Journal 2:3-4."), entry)

    def test_round5_venue_line_at_the_end_of_the_text_stays_inside_the_entry(self):
        entry = self._buried_entry("PLoS ONE 2019.")
        self.assertTrue(entry.endswith("PLoS ONE 2019."), entry)


_VIJI = "Viji, A., and R. Girdhar. Memory and Loss. Oxford UP, 2015."
_MORRISON = "Morrison, Toni. Beloved. Knopf, 1987."


def _mla(sentence, *entries):
    return mla.build([sentence], _refs(*entries), 1, "m1")


class TestMlaNarrativePage(unittest.TestCase):
    def test_coordinated_authors_then_page_bind(self):
        claims, citations, _r, debug = _mla(
            "Viji and Girdhar read loss as a structuring absence (63).", _VIJI, _MORRISON)
        self.assertEqual(len(claims), 1)
        self.assertEqual([c["ref_number"] for c in citations], [1])
        self.assertEqual(debug["orphans"], [])

    def test_as_author_writes_then_page_binds(self):
        claims, citations, _r, _d = _mla(
            "As Morrison writes, the past is never past (88).", _VIJI, _MORRISON)
        self.assertEqual(len(claims), 1)
        self.assertEqual([c["ref_number"] for c in citations], [2])

    def test_page_without_an_author_stays_unread(self):
        claims, citations, _r, debug = _mla("The past is never past (88).", _VIJI, _MORRISON)
        self.assertEqual((claims, citations, debug["orphans"]), ([], [], []))

    def test_author_missing_from_works_cited_is_an_orphan(self):
        claims, citations, _r, debug = _mla(
            "As Fakeman writes, the past is never past (88).", _VIJI, _MORRISON)
        self.assertEqual(len(claims), 1)
        self.assertIsNone(citations[0]["ref_id"])
        self.assertEqual([o["surname"] for o in debug["orphans"]], ["fakeman"])

    def test_two_works_cited_authors_are_not_guessed(self):
        claims, citations, _r, debug = _mla(
            "Morrison and the critic Viji read the archive differently (63).", _VIJI, _MORRISON)
        self.assertEqual((claims, citations), ([], []))
        self.assertEqual([(s["reason"], s["sentence_index"]) for s in debug["suppressed_markers"]],
                         [("mla_page_author_ambiguous", 1)])

    def test_wrong_coauthor_is_still_ambiguous(self):
        _c, citations, _r, debug = _mla(
            "Viji and Sharma read loss as an absence (63).", _VIJI)
        self.assertIsNone(citations[0]["ref_id"])
        self.assertEqual(len(debug["ambiguities"]), 1)


class TestMlaNarrativePageNeverBindsTheWrongAuthor(unittest.TestCase):
    def _suppressed(self, sentence):
        claims, citations, _r, debug = _mla(sentence, _VIJI, _MORRISON)
        return claims, citations, debug

    def test_page_after_another_authors_claim_is_not_bound_to_a_cited_name(self):
        claims, citations, debug = self._suppressed(
            "Fakeman argues that memory fails (Morrison 12), and that it returns (88).")
        self.assertEqual([c["ref_number"] for c in citations], [2])
        self.assertEqual([(s["marker_raw"], s["reason"], s["candidates"])
                          for s in debug["suppressed_markers"]],
                         [("(88)", "mla_page_author_ambiguous", ["fakeman", "morrison"])])
        self.assertEqual(debug["orphans"], [])

    def test_the_reading_author_is_not_the_name_being_read(self):
        claims, citations, debug = self._suppressed(
            "Smith reads Morrison against the grain (41).")
        self.assertEqual((claims, citations), ([], []))
        self.assertEqual([(s["reason"], s["candidates"]) for s in debug["suppressed_markers"]],
                         [("mla_page_author_ambiguous", ["morrison", "smith"])])

    def test_possessive_name_binds_nothing(self):
        for apostrophe in ("'", "\u2019"):
            claims, citations, debug = self._suppressed(
                f"Morrison{apostrophe}s critics found the novel difficult (63).")
            self.assertEqual((claims, citations), ([], []), apostrophe)
            self.assertEqual([s["reason"] for s in debug["suppressed_markers"]],
                             ["mla_page_possessive_author"], apostrophe)

    def test_enumeration_items_are_no_pages(self):
        claims, citations, debug = self._suppressed(
            "Morrison lists two aims: (1) memory and (2) forgetting.")
        self.assertEqual((claims, citations, debug["orphans"]), ([], [], []))
        self.assertEqual([s["reason"] for s in debug["suppressed_markers"]],
                         ["enumeration", "enumeration"])

    def test_a_pronoun_is_no_author(self):
        claims, citations, debug = self._suppressed(
            "She writes that the past is never past (88).")
        self.assertEqual((claims, citations, debug["orphans"]), ([], [], []))

    def test_controls_the_named_author_still_binds(self):
        _c, citations, _r, _d = _mla(
            "Viji and Girdhar read loss as a structuring absence (63).", _VIJI, _MORRISON)
        self.assertEqual([c["ref_number"] for c in citations], [1])
        _c, citations, _r, _d = _mla(
            "As Morrison writes, the past is never past (88).", _VIJI, _MORRISON)
        self.assertEqual([c["ref_number"] for c in citations], [2])
        _c, citations, _r, _d = _mla(
            "Morrison argues that memory fails (12).", _VIJI, _MORRISON)
        self.assertEqual([c["ref_number"] for c in citations], [2])


class TestMlaReaderPreference(unittest.TestCase):
    """The reader of a page-only parenthetical is a capitalised proper name; a Works Cited
    reader beats a later one that is not; a possessive of a work is the author's own."""

    def _cites(self, sentence):
        _c, citations, _r, debug = _mla(sentence, _VIJI, _MORRISON)
        return [c["ref_number"] for c in citations], debug

    def test_a_character_the_author_reports_is_no_rival_reader(self):
        nums, debug = self._cites("Morrison writes that Sethe says she is tired (12).")
        self.assertEqual((nums, debug["suppressed_markers"], debug["orphans"]), ([2], [], []))

    def test_a_common_noun_subject_is_no_reader(self):
        nums, debug = self._cites("Critics argue that Morrison rewrites the slave narrative (41).")
        self.assertEqual((nums, debug["suppressed_markers"]), ([2], []))

    def test_control_a_reader_who_is_not_in_works_cited_still_blocks(self):
        nums, debug = self._cites("Fakeman argues that Morrison rewrites the slave narrative (41).")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in debug["suppressed_markers"]],
                         ["mla_page_author_ambiguous"])

    def test_a_character_reporting_before_an_explicit_cite_stays_ambiguous(self):
        # "Sethe says … (Morrison 12), and insists on it (18)": Sethe cannot be told from
        # "Fakeman argues … (Morrison 12), and that it returns (88)" by anything but the
        # verb, so the page is recorded, not bound (policy decision pending).
        nums, debug = self._cites("Sethe says that she will never run again (Morrison 12), "
                                  "and insists on it (18).")
        self.assertEqual(nums, [2])
        self.assertEqual([(s["marker_raw"], s["reason"]) for s in debug["suppressed_markers"]],
                         [("(18)", "mla_page_author_ambiguous")])


class TestMlaPossessiveOfAWork(unittest.TestCase):
    def _cites(self, sentence):
        _c, citations, _r, debug = _mla(sentence, _VIJI, _MORRISON)
        return [c["ref_number"] for c in citations], debug["suppressed_markers"]

    def test_possessive_before_a_work_binds_the_author(self):
        for s in ("In Morrison\u2019s Beloved, Sethe kills her child rather than return (63).",
                  "In Morrison's Beloved, Sethe kills her child rather than return (63).",
                  "Morrison's novel argues that memory fails (63)."):
            nums, suppressed = self._cites(s)
            self.assertEqual((nums, suppressed), ([2], []), s)

    def test_possessive_before_a_person_noun_is_still_suppressed(self):
        for noun in ("critics", "readers", "reviewers", "students", "scholars", "detractors",
                     "admirers", "biographers"):
            nums, suppressed = self._cites(f"Morrison's {noun} found the novel difficult (63).")
            self.assertEqual(nums, [], noun)
            self.assertEqual([s["reason"] for s in suppressed],
                             ["mla_page_possessive_author"], noun)

    def test_possessive_work_with_another_reader_is_ambiguous(self):
        nums, suppressed = self._cites("Smith reads Morrison's Beloved against the grain (41).")
        self.assertEqual(nums, [])
        self.assertEqual([s["reason"] for s in suppressed], ["mla_page_author_ambiguous"])


_SMITH_MAY = "Smith, A., & May, R. (1976). Chaos in maps. Nature, 261, 1-9."


class TestUnreadStopNameInsideAReadCite(unittest.TestCase):
    @staticmethod
    def _recorded(sentence, *entries):
        from core.parse.citation_schemes import author_year as ay_scheme
        _c, citations, _r, debug = ay_scheme.build([sentence], _refs(*entries), 1, "m1")
        return citations, [s for s in debug["suppressed_markers"]
                           if s["reason"] == "stop_name_read_as_date"]

    def test_joint_cite_with_a_separate_may_entry_records_no_date(self):
        citations, recorded = self._recorded("Smith and May (1976) showed chaos.",
                                             _SMITH_MAY, _MAY)
        self.assertEqual([c["ref_number"] for c in citations], [1])
        self.assertEqual(recorded, [])

    def test_joint_cite_alone_records_no_date(self):
        citations, recorded = self._recorded("Smith and May (1976) showed chaos.", _SMITH_MAY)
        self.assertEqual(([c["ref_number"] for c in citations], recorded), ([1], []))

    def test_joint_cite_in_a_later_chunk_of_a_group_records_no_date(self):
        jones = "Jones, A. (2018). Title. J Test, 1, 1-2."
        _c, recorded = self._recorded("Chaos is generic (Jones, 2018; Smith and May, 1976).",
                                      jones, _SMITH_MAY, _MAY)
        self.assertEqual(recorded, [])

    def test_separate_entries_bind_nothing_and_record_may_as_unread(self):
        # No joint entry: Smith's sole entry lacks the co-author May, so the cite stays
        # unbound, and the May mention, read by no cite, is recorded rather than dropped.
        smith = "Smith, J. (1976). Chaos again. Nature, 262, 1-9."
        citations, recorded = self._recorded("Smith and May (1976) showed chaos.", _MAY, smith)
        self.assertEqual([c["ref_number"] for c in citations], [None])  # unbound
        self.assertEqual([(r["marker_raw"], r["ref_numbers"]) for r in recorded],
                         [("May (1976)", [1])])

    def test_control_a_mention_the_group_never_read_is_still_recorded(self):
        jones = "Jones, A. (2018). Title. J Test, 1, 1-2."
        _c, recorded = self._recorded("The trial ended (Jones, 2018; May 1976).", jones, _MAY)
        self.assertEqual([r["marker_raw"] for r in recorded], ["May 1976"])

    def test_control_a_lone_date_mention_is_still_recorded(self):
        _c, recorded = self._recorded("The trial ended (May 1976).", _SMITH_MAY, _MAY)
        self.assertEqual([r["marker_raw"] for r in recorded], ["(May 1976)"])


class TestAccordingToIsACitingContext(unittest.TestCase):
    def test_according_to_a_month_named_author_cites(self):
        self.assertEqual(_hits("According to May (1976), chaos is generic."), ["May (1976)"])
        self.assertEqual(
            ay.unread_stop_name_years("According to May (1976), chaos is generic.",
                                      _refs(_MAY)), [])

    def test_control_a_date_after_to_stays_a_date(self):
        self.assertEqual(_hits("Recruitment was extended to May (1976) only."), [])


class TestAcronymAuthorRun(unittest.TestCase):
    _BIB = (
        "World Health Organization. (2020). Global report on things. WHO Press.\n"
        "National Institute for Health and Care Excellence (NICE). (2019). Guideline on stuff. London: NICE.\n"
        "Smith, J. (2018). Benefit in patients. Journal of Tests, 11(1), 1-10.\n"
        "Jones, A. (2017). Other thing. Journal of Tests, 12, 1-10.\n"
        "Zed, B. (2016). Last one. Journal of Tests, 12, 11-20.\n")

    def test_acronym_entry_is_its_own_reference(self):
        refs = _split_authoryear_references(self._BIB)
        self.assertEqual(len(refs), 5)
        self.assertTrue(refs[1].startswith("National Institute"))
        self.assertNotIn("National Institute", refs[0])

    def test_control_acronym_in_a_wrapped_title_stays_in_its_entry(self):
        bib = self._BIB.replace("Global report on things. WHO Press.",
                                "Global report on things (WHO)\nfor children. WHO Press.")
        refs = _split_authoryear_references(bib)
        self.assertEqual(len(refs), 5)
        self.assertIn("for children", refs[0])


class TestFlatImportFallback(unittest.TestCase):
    def test_reverse_pass_imports_without_the_package(self):
        import subprocess
        code = ("import sys; sys.path.insert(0, %r); import authoryear_reverse as r; "
                "print(r.find_intext_reverse('x', []))" % str(_PROJECT_ROOT / "core" / "parse"))
        proc = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True,
                              text=True, cwd=str(_PROJECT_ROOT))
        self.assertEqual(proc.returncode, 0, proc.stderr)


class TestMlaPossessiveWhitelist(unittest.TestCase):
    """FB3 A6: a possessive names the author only before a title or a work noun."""

    def _cites(self, sentence):
        _c, citations, _r, debug = _mla(sentence, _VIJI, _MORRISON)
        return [c["ref_number"] for c in citations], [
            s["reason"] for s in debug["suppressed_markers"]]

    def test_a_possessive_before_anything_else_is_the_pages_of_someone_else(self):
        for s in ("Morrison's early critics claim that the novel fails (41).",
                  "Morrison's harshest critics argue that the ending fails (41).",
                  "Morrison's editor recalls that the chapter was cut (41).",
                  "Morrison's interviewer notes that she paused (41).",
                  "Morrison's contemporaries wrote that the form was dead (41)."):
            self.assertEqual(self._cites(s), ([], ["mla_page_possessive_author"]), s)

    def test_controls_keep_binding_to_morrison(self):
        for s in ("In Morrison's Beloved, Sethe kills her child rather than return (63).",
                  "Morrison's novel argues that memory fails (63).",
                  "Morrison's own words show that memory fails (63)."):
            self.assertEqual(self._cites(s), ([2], []), s)

    def test_a_title_after_a_possessive_is_no_reader(self):
        for s in ("Morrison's Beloved shows that memory fails (63).",
                  "Morrison\u2019s Beloved shows that memory fails (63)."):
            self.assertEqual(self._cites(s), ([2], []), s)

    def test_a_possessive_person_noun_then_a_named_reader_binds_the_reader(self):
        self.assertEqual(
            self._cites("Morrison's biographer Viji notes that she cut it (41)."), ([1], []))


class TestMlaFirstReaderStopsAtAClauseBreak(unittest.TestCase):
    """FB3 A6(b): the first reader governs only inside its own that-clause."""

    def _cites(self, sentence):
        _c, citations, _r, debug = _mla(sentence, _VIJI, _MORRISON)
        return [c["ref_number"] for c in citations], [
            s["reason"] for s in debug["suppressed_markers"]]

    def test_a_later_uncited_author_after_a_clause_break_is_ambiguous(self):
        for s in ("Morrison argues that memory fails, but as Bloom writes, it also heals (41).",
                  "Morrison writes that Sethe says no; Bloom argues otherwise (41).",
                  "As Bloom writes, Morrison distrusts closure (274)."):
            self.assertEqual(self._cites(s), ([], ["mla_page_author_ambiguous"]), s)

    def test_a_character_inside_the_that_clause_does_not_unseat_the_author(self):
        self.assertEqual(
            self._cites("Morrison writes that Sethe says she is tired (12)."), ([2], []))


_SMITH_J = "Smith, J. (2019). Benefit in younger patients. Journal of Tests, 11(1), 1-10."
_SMITH_KJ = "Smith, K. J. (2019). Benefit in younger patients. Journal of Tests, 11(1), 1-10."
_MAY_R = "May, R. (1976). Simple models. Nature, 261, 459-467."
_SMITH_76 = "Smith, J. (1976). Other things. Journal of Tests, 1, 1-9."


def _build(sentence, *entries):
    from core.parse.citation_schemes import author_year as ay_scheme
    _c, citations, _r, debug = ay_scheme.build([sentence], _refs(*entries), 1, "m1")
    return citations, debug


class TestFb3AuthorYear(unittest.TestCase):
    def test_b3_parenthetical_group_descriptor_with_the_article_is_recorded(self):
        _c, debug = _build("A benefit was reported (The Italian group, 2017).", _SMITH_J)
        self.assertEqual([(s["marker_raw"], s["reason"]) for s in debug["suppressed_markers"]],
                         [("(The Italian group, 2017)", "group_descriptor")])
        # Control: a real author named Italian is still read.
        cits, _d = _build("A benefit was reported (The Italian group, 2017).",
                          "Italian, K. (2017). Foo. Journal of Tests, 1, 1-9.")
        self.assertEqual([c["ref_number"] for c in cits], [1])

    def test_b4i_narrative_cite_reads_its_initials(self):
        cits, debug = _build("As J. Smith (2019) showed, mortality fell.", _SMITH_KJ)
        self.assertEqual([c.get("ref_number") for c in cits], [None])
        self.assertEqual(len(debug["ambiguities"]), 1)
        for s, entry in (("As J. Smith (2019) showed, mortality fell.", _SMITH_J),
                         ("As J. R. Smith (2019) showed, mortality fell.", _SMITH_J),
                         ("As Smith (2019) showed, mortality fell.", _SMITH_KJ),
                         # A capital ending "vitamin D." is no initial of Smith's.
                         ("Levels rose with vitamin D. Smith (2019) showed this.", _SMITH_KJ),
                         ("In the study by Dr J. Smith (2019) mortality fell.", _SMITH_J)):
            cits, _d = _build(s, entry)
            self.assertEqual([c["ref_number"] for c in cits], [1], s)
        cits, _d = _build("In the study by J. Smith (2019) mortality fell.", _SMITH_KJ)
        self.assertEqual([c.get("ref_number") for c in cits], [None])

    def test_b4ii_stop_name_before_a_named_author_is_ambiguous(self):
        # The lone Smith is not bound over the joint
        # work; May's reading is the cite, ambiguous against the lone May entry.
        for s in ("May and Smith (1976) showed chaos.", "May & Smith (1976) showed chaos."):
            cits, debug = _build(s, _SMITH_76, _MAY_R)
            self.assertEqual([c["ref_number"] for c in cits], [None], s)
            self.assertEqual([[c["ref_number"] for c in a["candidates"]]
                              for a in debug["ambiguities"]], [[2]], s)
            self.assertEqual(debug["suppressed_markers"], [], s)

    def test_b4ii_joint_entry_is_bound_when_one_exists(self):
        joint = "May, R., & Smith, J. (1976). Joint. Journal of Tests, 1, 1-9."
        cits, debug = _build("May and Smith (1976) showed chaos.", joint, _SMITH_76, _MAY_R)
        self.assertEqual(([c["ref_number"] for c in cits], debug["suppressed_markers"]),
                         ([1], []))

    def test_b4ii_controls(self):
        # The month reading is untouched, and "Smith and May" still resolves.
        cits, debug = _build("In May and Smith (1976) enrolment closed.", _SMITH_76, _MAY_R)
        self.assertEqual(debug["suppressed_markers"], [])
        joint = "Smith, J., & May, R. (1976). Joint. Journal of Tests, 1, 1-9."
        cits, debug = _build("Smith and May (1976) showed chaos.", joint, _MAY_R)
        self.assertEqual(([c["ref_number"] for c in cits], debug["suppressed_markers"]),
                         ([1], []))

    def test_b4iii_ambiguity_whose_candidates_all_carry_the_stop_name_adds_no_record(self):
        a = "Smith, J., & May, R. (1976a). Joint a. Journal of Tests, 1, 1-9."
        b = "Smith, J., & May, R. (1976b). Joint b. Journal of Tests, 1, 1-9."
        cits, debug = _build("Smith and May (1976) showed chaos.", a, b, _MAY_R)
        self.assertEqual((len(debug["ambiguities"]), debug["suppressed_markers"]), (1, []))
        # Control: when a candidate lacks the stop name, the mention is still recorded.
        c = "Smith, J., & Long, R. (1976b). Joint b. Journal of Tests, 1, 1-9."
        cits, debug = _build("Smith and May (1976) showed chaos.", a, c, _MAY_R)
        self.assertEqual([x["ref_number"] for x in cits], [1])


class TestFb4ParticleLedCoauthorOfAStopName(unittest.TestCase):
    """FB4 residual: "May and van der Berg (1976)" is recorded, never dropped."""

    def test_the_joint_mention_with_a_particle_coauthor_is_recorded(self):
        joint = "May, R., & van der Berg, K. (1976). Models. Nature, 261, 1-9."
        got = ay.unread_stop_name_years("May and van der Berg (1976) showed chaos.",
                                        _refs(joint))
        self.assertEqual([u["marker_raw"] for u in got], ["May and van der Berg (1976)"])

    def test_control_a_plain_coauthor_is_still_recorded_and_a_date_is_not(self):
        joint = "May, R., & Smith, A. (1976). Models. Nature, 261, 1-9."
        got = ay.unread_stop_name_years("May and Smith (1976) showed chaos.", _refs(joint))
        self.assertEqual([u["marker_raw"] for u in got], ["May and Smith (1976)"])
        self.assertEqual(ay.unread_stop_name_years("Follow-up ran until May and van der Berg.",
                                                   _refs(joint)), [])


if __name__ == "__main__":
    unittest.main()
