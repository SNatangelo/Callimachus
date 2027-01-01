#!/usr/bin/env python3
# tests/test_a1_followup_authoryear.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A1 follow-up, author-year: the cases the second review reproduced.

1. "(Smith et al., 2019)" against a ONE-author entry is no silent bind.
2. A manuscript citing only month/preposition surnames ("May (1976)") is author-year.
3. "(WHO, 2020)" reaches "World Health Organization. (2020)".
4. "(Mueller, 2015)" reaches "Müller, P. (2015)".
5. "(L. Wang, 2020)" / "(Y. Wang, 2020)" are told apart by their initials.
6. "The Italian group (2017)" names no author.
7. A particle co-author ("Van Cutsem") contradicts a lone-author entry.
8. The word files live in authoryear_lexicon; authoryear no longer re-exports them.
9. The author-year modules import flat, like their neighbours.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import authoryear as ay
from core.parse import citation_schemes
from core.parse.citation_schemes import author_year as ay_scheme
from core.parse.parsing_common import _make_reference


def _refs(*entries):
    refs = []
    for n, raw in enumerate(entries, 1):
        ref = _make_reference(n, raw)
        surname, year, suffix = ay.entry_key(raw)
        ref.update(ay_surname=surname, ay_year=year, ay_suffix=suffix or "")
        refs.append(ref)
    return refs


def _kinds(sentence, refs, acronyms=()):
    by_sy = ay.build_index(refs, acronyms)
    return [ay.match(c, by_sy) for c in ay.find_intext(sentence)]


def _build(sentences, refs):
    _c, citations, _r, diag = ay_scheme.build(sentences, refs, 1, "ms")
    return citations, diag


_SMITH = "Smith, J. (2019). Benefit in younger patients. Journal of Tests, 11(1), 1-10."
_SMITH3 = ("Smith, J., Jones, K., & Lee, L. (2019). Benefit in older patients. "
           "Journal of Tests, 11(2), 11-20.")


class TestEtAlAgainstOneAuthor(unittest.TestCase):
    def test_et_al_against_a_lone_author_is_ambiguous_with_the_entry(self):
        refs = _refs(_SMITH)
        [(kind, res)] = _kinds("Mortality fell by half (Smith et al., 2019).", refs)
        self.assertEqual(kind, "ambiguous")
        self.assertEqual([r["ref_number"] for r in res], [1])

    def test_et_al_against_three_authors_binds(self):
        [(kind, res)] = _kinds("Mortality fell (Smith et al., 2019).", _refs(_SMITH3))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_bare_surname_against_a_lone_author_binds(self):
        [(kind, res)] = _kinds("Mortality fell (Smith, 2019).", _refs(_SMITH))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))


_BIB_STOP = [
    "June, C. H., & Sadelain, M. (2018). Chimeric antigen receptor therapy. "
    "New England Journal of Medicine, 379(1), 64-73.",
    "May, R. M. (1976). Simple mathematical models with very complicated dynamics. "
    "Nature, 261, 459-467.",
    "To, K. K. W., Tsang, O. T., & Yip, C. C. (2020). Temporal profiles of viral load. "
    "Lancet Infectious Diseases, 20(5), 565-574.",
]


class TestStopNameSurnamesDetectAuthorYear(unittest.TestCase):
    def test_narrative_stop_name_cites_make_the_manuscript_author_year(self):
        sentences = [
            "June and Sadelain (2018) described CAR T cells as living drugs.",
            "May (1976) showed that simple models can be chaotic.",
            "To et al. (2020) found that viral load peaks in the first week.",
        ]
        refs = _refs(*_BIB_STOP)
        scheme = citation_schemes.select(" ".join(sentences), sentences, refs, mode="auto")
        self.assertEqual(scheme.NAME, "author-year")
        citations, diag = _build(sentences, refs)
        self.assertEqual(sorted(c["ref_number"] for c in citations), [1, 2, 3])
        self.assertEqual(diag["orphans"], [])

    def test_a_month_before_a_year_does_not_flip_a_numeric_manuscript(self):
        sentences = ["Enrolment closed in May (2019) after the first trial [1].",
                     "Benefit was seen in younger patients [2]."]
        refs = _refs(*_BIB_STOP)
        scheme = citation_schemes.select(" ".join(sentences), sentences, refs, mode="auto")
        self.assertEqual(scheme.NAME, "numeric")


_WHO = ("World Health Organization. (2020). Global report on infection prevention. "
        "Geneva: WHO Press.")
_NICE = ("National Institute for Health and Care Excellence. (2019). Sepsis guideline. "
         "London: NICE.")
_CDC = ("Centers for Disease Control and Prevention. (2021). Surveillance summary. "
        "Atlanta: CDC.")


class TestOrganisationAcronym(unittest.TestCase):
    def test_acronym_after_the_bracket_definition_binds_to_the_entry(self):
        sentences = ["Guidance exists (World Health Organization [WHO], 2020).",
                     "It was repeated later (WHO, 2020)."]
        citations, diag = _build(sentences, _refs(_WHO, _NICE))
        self.assertEqual([c["ref_number"] for c in citations], [1, 1])
        self.assertEqual(diag["orphans"], [])

    def test_acronym_defined_in_the_document_that_is_not_the_initials(self):
        sentences = ["Reports came (Centers for Disease Control and Prevention [CDC], 2021).",
                     "Others agreed (CDC, 2021)."]
        citations, diag = _build(sentences, _refs(_CDC))
        self.assertEqual([c["ref_number"] for c in citations], [1, 1])
        self.assertEqual(diag["orphans"], [])

    def test_acronym_of_two_organisations_is_ambiguous(self):
        other = ("Western Hemisphere Organization. (2020). Another report. Lima: WHO.")
        [(kind, res)] = _kinds("See (WHO, 2020).", _refs(_WHO, other))
        self.assertEqual((kind, len(res)), ("ambiguous", 2))

    def test_unrelated_acronym_stays_an_orphan(self):
        [(kind, _res)] = _kinds("See (UNICEF, 2020).", _refs(_WHO, _NICE))
        self.assertEqual(kind, "orphan")


_MULLER = "Müller, P. (2015). Gedächtnis und Zeit. Journal of Tests, 3(1), 1-9."


class TestGermanTransliteration(unittest.TestCase):
    def test_mueller_reaches_the_umlaut_entry(self):
        [(kind, res)] = _kinds("As shown (Mueller, 2015).", _refs(_MULLER))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_muller_still_binds(self):
        [(kind, res)] = _kinds("As shown (Muller, 2015).", _refs(_MULLER))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_mueller_without_any_such_entry_is_an_orphan(self):
        refs = _refs("Smith, J. (2015). Other work. Journal of Tests, 3(1), 1-9.")
        [(kind, _res)] = _kinds("As shown (Mueller, 2015).", refs)
        self.assertEqual(kind, "orphan")

    def test_two_entries_answering_to_the_name_are_ambiguous(self):
        refs = _refs(_MULLER, "Müller, K. (2015). Zweite Arbeit. Journal of Tests, 4(1), 1-9.")
        [(kind, res)] = _kinds("As shown (Mueller, 2015).", refs)
        self.assertEqual((kind, len(res)), ("ambiguous", 2))

    def test_a_real_mueller_is_not_made_ambiguous_by_the_umlaut_alias(self):
        refs = _refs("Müller, A. (2019). Eine Arbeit. Journal of Tests, 3(1), 1-9.",
                     "Mueller, B. (2019). Zweite Arbeit. Journal of Tests, 4(1), 1-9.")
        [(kind, res)] = _kinds("As shown (Mueller, 2019).", refs)
        self.assertEqual((kind, res["ref_number"]), ("unique", 2))
        # Control: the umlaut entry is still reached when no printed Mueller exists.
        [(kind, res)] = _kinds("As shown (Mueller, 2019).", refs[:1])
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_ss_for_eszett(self):
        refs = _refs("Weiß, A. (2016). Farbe. Journal of Tests, 3(1), 1-9.")
        [(kind, res)] = _kinds("As shown (Weiss, 2016).", refs)
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))


_WANG_L = "Wang, L. (2020). First study. Journal of Tests, 5(1), 1-9."
_WANG_Y = "Wang, Y. (2020). Second study. Journal of Tests, 5(2), 10-19."


class TestCitedInitials(unittest.TestCase):
    def test_each_wang_binds_to_the_entry_with_its_initial(self):
        refs = _refs(_WANG_L, _WANG_Y)
        got = _kinds("Two groups (L. Wang, 2020) and (Y. Wang, 2020) agree.", refs)
        self.assertEqual([(k, r["ref_number"]) for k, r in got], [("unique", 1), ("unique", 2)])

    def test_initials_matching_no_candidate_stay_ambiguous_with_all(self):
        [(kind, res)] = _kinds("A third group (Z. Wang, 2020) agrees.", _refs(_WANG_L, _WANG_Y))
        self.assertEqual((kind, sorted(r["ref_number"] for r in res)), ("ambiguous", [1, 2]))

    def test_no_initials_in_the_cite_stays_ambiguous(self):
        [(kind, res)] = _kinds("A group (Wang, 2020) agrees.", _refs(_WANG_L, _WANG_Y))
        self.assertEqual((kind, len(res)), ("ambiguous", 2))


_ADA_PERSON = "Ada, L. (2019). A first study. Journal of Tests, 1(1), 1-9."
_ADA_ORG = ("American Diabetes Association. (2019). Standards of care. "
            "Diabetes Care, 42(1), 1-9.")


class TestAliasKeysNeverCompeteWithPrintedKeys(unittest.TestCase):
    def test_a_real_ada_is_not_made_ambiguous_by_the_initials_acronym(self):
        [(kind, res)] = _kinds("As shown (Ada, 2019).", _refs(_ADA_PERSON, _ADA_ORG))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_control_the_acronym_alone_still_reaches_the_organisation(self):
        [(kind, res)] = _kinds("As shown (ADA, 2019).", _refs(_ADA_ORG))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))
        [(kind, res)] = _kinds("See (WHO, 2020).", _refs(_WHO))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))


class TestParticleShapedCoauthorSurname(unittest.TestCase):
    _CLARK_C = "Clark, C. (2018). Title. J Test, 1, 1-2."
    _CLARK_KL = "Clark, K., & Le, Q. (2018). Title. J Test, 2, 3-4."

    def test_le_as_the_second_author_binds_the_two_author_entry(self):
        refs = _refs(self._CLARK_C, self._CLARK_KL)
        for text in ("Vectors improved (Clark and Le, 2018).",
                     "Clark and Le (2018) improved vectors."):
            [(kind, res)] = _kinds(text, refs)
            self.assertEqual((kind, res["ref_number"]), ("unique", 2), text)

    def test_control_a_co_author_the_lone_entry_lacks_stays_ambiguous(self):
        [(kind, res)] = _kinds("Vectors improved (Clark and Le, 2018).",
                               _refs(self._CLARK_C))
        self.assertEqual((kind, [r["ref_number"] for r in res]), ("ambiguous", [1]))

    def test_stop_name_joined_by_and_is_a_co_author(self):
        # "May" is a month word, but joined by "and" to a named author it is that
        # author's co-author: the joint entry wins over a sole-Smith one.
        smith = "Smith, J. (1976). Chaos again. Nature, 262, 1-9."
        joint = "Smith, A., & May, R. (1976). Chaos in maps. Nature, 261, 1-9."
        may = "May, R. (1976). Simple models. Nature, 261, 459-467."
        for text in ("Smith and May (1976) showed chaos.", "Chaos is generic (Smith & May, 1976)."):
            [(kind, res)] = _kinds(text, _refs(smith, may, joint))
            self.assertEqual((kind, res["ref_number"]), ("unique", 3), text)

    def test_control_a_stop_name_not_joined_by_and_is_no_co_author(self):
        cite = ay.find_intext("Chaos was reported (Smith, 1976) in May.")[0]
        self.assertEqual(cite["coauthors"], [])

    def test_particle_that_heads_a_name_is_still_no_co_author_key(self):
        cite = ay.find_intext("It held (Smith and Van Cutsem, 2016).")[0]
        self.assertEqual(cite["named_coauthors"], ["cutsem"])


class TestInitialsAgainstALoneEntry(unittest.TestCase):
    def test_contradicted_initials_of_the_only_candidate_are_ambiguous(self):
        [(kind, res)] = _kinds("A group (L. Wang, 2020) agrees.", _refs(_WANG_Y))
        self.assertEqual((kind, [r["ref_number"] for r in res]), ("ambiguous", [1]))

    def test_matching_initials_of_the_only_candidate_bind(self):
        [(kind, res)] = _kinds("A group (Y. Wang, 2020) agrees.", _refs(_WANG_Y))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_an_entry_with_unreadable_initials_is_not_contradicted(self):
        refs = _refs("Wang. (2020). Third study. Journal of Tests, 5(3), 20-29.")
        self.assertEqual(refs[0]["ay_surname"], "wang")
        [(kind, res)] = _kinds("A group (L. Wang, 2020) agrees.", refs)
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))


class TestInitialsAreCompatibleWhenOneStartsTheOther(unittest.TestCase):
    _SMITH_J = "Smith, J. (2019). A study. Journal of Tests, 1(1), 1-9."
    _SMITH_JP = "Smith, J. P. (2019). A study. Journal of Tests, 1(1), 1-9."

    def test_more_initials_than_the_lone_entry_prints_bind(self):
        [(kind, res)] = _kinds("It held (J. R. Smith, 2019).", _refs(self._SMITH_J))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_hyphenated_initials_read_as_both(self):
        self.assertEqual(ay.find_intext("It held (J.-P. Smith, 2019).")[0]["initials"], "JP")
        [(kind, res)] = _kinds("It held (J.-P. Smith, 2019).", _refs(self._SMITH_JP))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_control_a_different_initial_stays_ambiguous(self):
        [(kind, res)] = _kinds("A group (L. Wang, 2020) agrees.", _refs(_WANG_Y))
        self.assertEqual((kind, [r["ref_number"] for r in res]), ("ambiguous", [1]))

    def test_the_entry_with_every_cited_initial_beats_a_shorter_one(self):
        refs = _refs(self._SMITH_J, self._SMITH_JP)
        [(kind, res)] = _kinds("It held (J. P. Smith, 2019).", refs)
        self.assertEqual((kind, res["ref_number"]), ("unique", 2))

    def test_a_shorter_entry_narrows_away_a_contradicted_one(self):
        refs = _refs(self._SMITH_J, "Smith, K. (2019). Other. Journal of Tests, 2(1), 1-9.")
        [(kind, res)] = _kinds("It held (J. R. Smith, 2019).", refs)
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))


class TestGroupDescriptor(unittest.TestCase):
    def test_a_nationality_is_no_group_head(self):
        self.assertEqual(ay.find_intext("The Italian group (2017) found a benefit."), [])
        self.assertEqual(ay.find_intext("The same group (2017) found a benefit."), [])

    def test_the_dropped_descriptor_is_recorded_as_suppressed(self):
        claims, citations, _r, diag = ay_scheme.build(
            ["The Italian group (2017) reported a benefit."], _refs(_SMITH), 1, "ms")
        self.assertEqual((claims, citations, diag["orphans"]), ([], [], []))
        self.assertEqual(
            [(x["marker_raw"], x["reason"], x["sentence_index"])
             for x in diag["suppressed_markers"]],
            [("Italian group (2017)", "group_descriptor", 1)])

    def test_a_bound_descriptor_mention_is_no_suppressed_one(self):
        french = "French, K. (2017). A trial. Journal of Tests, 3(1), 1-9."
        claims, citations, _r, diag = ay_scheme.build(
            ["The French group (2017) reported a benefit."], _refs(french), 1, "ms")
        self.assertEqual([c["ref_number"] for c in citations], [1])
        self.assertEqual(diag["suppressed_markers"], [])

    def test_the_parenthetical_form_is_recorded_too(self):
        _c, citations, _r, diag = ay_scheme.build(
            ["A benefit was reported (Italian group, 2017)."], _refs(_SMITH), 1, "ms")
        self.assertEqual(citations, [])
        self.assertEqual([(x["marker_raw"], x["reason"]) for x in diag["suppressed_markers"]],
                         [("(Italian group, 2017)", "group_descriptor")])

    def test_control_a_named_group_records_no_suppression(self):
        _c, _cit, _r, diag = ay_scheme.build(
            ["The Smith group (2019) found a benefit."], _refs(_SMITH), 1, "ms")
        self.assertEqual(diag["suppressed_markers"], [])

    def test_a_named_group_is_still_an_orphan_without_an_entry(self):
        citations, diag = _build(["The Fakeman group (2017) found a benefit."], _refs(_SMITH))
        self.assertEqual([o["surname"] for o in diag["orphans"]], ["fakeman"])

    def test_a_named_group_with_an_entry_binds(self):
        citations, diag = _build(["The Smith group (2019) found a benefit."], _refs(_SMITH))
        self.assertEqual([c["ref_number"] for c in citations], [1])


class TestParticleCoauthor(unittest.TestCase):
    def test_capitalised_particle_coauthor_contradicts_a_lone_author(self):
        smith16 = "Smith, J. (2016). Benefit. Journal of Tests, 1(1), 1-9."
        for text in ("(Smith and Van Cutsem, 2016)", "(Smith and de Castro, 2016)"):
            [(kind, res)] = _kinds("It held " + text + ".", _refs(smith16))
            self.assertEqual((kind, len(res)), ("ambiguous", 1), text)

    def test_capitalised_particle_coauthor_binds_its_own_entry(self):
        entry = ("Smith, J., & Van Cutsem, E. (2016). Benefit. Journal of Tests, 1(1), 1-9.")
        [(kind, res)] = _kinds("It held (Smith and Van Cutsem, 2016).", _refs(entry))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))

    def test_matching_two_author_entry_with_particle_binds(self):
        entry = ("García-Campelo, R., & de Castro Carpeño, J. (2019). Lung study. "
                 "Journal of Tests, 2(1), 1-9.")
        [(kind, res)] = _kinds("It held (García-Campelo & de Castro Carpeño, 2019).", _refs(entry))
        self.assertEqual((kind, res["ref_number"]), ("unique", 1))


class TestConfigFileNamesLiveInLexicon(unittest.TestCase):
    def test_authoryear_does_not_reexport_the_config_paths(self):
        self.assertFalse(hasattr(ay, "_STOP_NAMES_FILE"))
        self.assertFalse(hasattr(ay, "_NOYEAR_FILE"))
        from core.parse import authoryear_lexicon as lexicon
        self.assertTrue(hasattr(lexicon, "_STOP_NAMES_FILE"))


class TestFlatImports(unittest.TestCase):
    def test_modules_import_flat(self):
        parse_dir = _PROJECT_ROOT / "core" / "parse"
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(parse_dir), str(_PROJECT_ROOT)]))
        code = ("import authoryear_lexicon, authoryear_entries, authoryear_reverse, "
                "authoryear_match; print('ok')")
        out = subprocess.run([sys.executable, "-c", code], cwd=str(parse_dir), env=env,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)


class TestFb4NarrativeInitialsAfterAGivenName(unittest.TestCase):
    """FB4 F2: narrative initials are read only after the sentence start, a bracket, ";" or
    "as"/"by"/"see"/"of"; after a capitalised word the letter is a middle initial."""

    _HUNT = "Huntington, S. P. (1996). The clash of civilizations. Simon & Schuster."
    _HUNT_P = "Huntington, P. (1996). Other. Journal of Tests, 1, 1-9."
    _SMITH_C = "Smith, C. (2019). Other. Journal of Tests, 12(1), 1-10."

    def _bound(self, sentence, *entries):
        cits, diag = _build([sentence], _refs(*entries))
        return [c.get("ref_number") for c in cits], len(diag.get("ambiguities", []))

    def test_a_middle_initial_after_a_given_name_is_not_a_cited_initial(self):
        s = "As Samuel P. Huntington (1996) argues, cultures clash."
        self.assertEqual(self._bound(s, self._HUNT, self._HUNT_P), ([None], 1))
        self.assertEqual(self._bound(s, self._HUNT), ([1], 0))
        self.assertEqual(self._bound(
            s, "Huntington, Samuel P. 1996. The Clash of Civilizations. New York: Simon & Schuster."),
            ([1], 0))
        self.assertEqual(self._bound("John B. Thompson (1995) describes mediated publicness.",
                                       "Thompson, J. B. (1995). The media and modernity. Polity."),
                         ([1], 0))
        self.assertEqual(self._bound("As George W. Bush (2010) wrote, decisions matter.",
                                       "Bush, G. W. (2010). Decision points. Crown."), ([1], 0))

    def test_a_capital_ending_the_previous_sentence_is_no_initial(self):
        for s in ("Patients had hepatitis B and C. Smith (2019) reported a benefit.",
                  "Responses were graded from A to E. Smith (2019) reported a benefit.",
                  "This followed World War I. Smith (2019) argues that it was inevitable.",
                  "Details are in Appendix A. Smith (2019) reported a benefit.",
                  "The meeting was held in Washington, D.C. Smith (2019) reported it.",
                  "Patients received vitamins A, C, and E. Smith (2019) reported a benefit.",
                  "They were assigned to Group B. Smith (2019) reported a benefit."):
            self.assertEqual(self._bound(s, _SMITH), ([1], 0), s)

    def test_a_trailing_capital_never_picks_one_of_two_same_surname_entries(self):
        s = "Patients had hepatitis B and C. Smith (2019) reported a benefit."
        self.assertEqual(self._bound(s, _SMITH, self._SMITH_C), ([None], 1))

    def test_controls_initials_after_as_still_narrow(self):
        self.assertEqual(self._bound("As J. Smith (2019) showed, mortality fell.", _SMITH),
                         ([1], 0))
        self.assertEqual(self._bound("It was true of vitamin D. Smith (2019) showed a benefit.",
                                       _SMITH), ([1], 0))


class TestFb5NarrativeInitialsLeads(unittest.TestCase):
    """FB5 H: narrative initials are read after the words that introduce a person; a capital
    list or range ("A to E", "B and C") and a capitalised word still make them no initial."""

    _SMITH_C = "Smith, C. (2019). Other. Journal of Tests, 12(1), 1-10."

    def _bound(self, sentence, *entries):
        cits, diag = _build([sentence], _refs(*entries))
        return [c.get("ref_number") for c in cits], len(diag.get("ambiguities", []))

    def test_the_introducing_words_let_the_initials_pick_the_right_smith(self):
        for s in ("According to J. Smith (2019), mortality fell.",
                  "In contrast, J. Smith (2019) found no change.",
                  "We found that J. Smith (2019) was right.",
                  "Dr J. Smith (2019) reported it.",
                  "One finding stands out: J. Smith (2019) reported it.",
                  "Following J. Smith (2019), we enrolled adults.",
                  "This agrees with J. Smith (2019) and others."):
            self.assertEqual(self._bound(s, _SMITH, self._SMITH_C), ([1], 0), s)
        self.assertEqual(self._bound("Unlike C. Smith (2019), we found no change.",
                                     _SMITH, self._SMITH_C), ([2], 0))

    def test_a_capital_list_or_range_before_the_cite_is_no_initial(self):
        for s in ("Responses were graded from A to E. Smith (2019) reported a benefit.",
                  "Patients had hepatitis B and C. Smith (2019) reported a benefit.",
                  "Patients received vitamins A, C, and E. Smith (2019) reported a benefit.",
                  "The meeting was held in Washington, D.C. Smith (2019) reported it."):
            self.assertEqual(self._bound(s, _SMITH, self._SMITH_C), ([None], 1), s)
            self.assertEqual(self._bound(s, _SMITH), ([1], 0), s)

    def test_a_lone_entry_contradicted_by_a_single_initial_stays_ambiguous(self):
        # Judgment: "B. Smith" after "as"/"of" may be a real second Smith missing from the
        # list; binding J. Smith silently would be wrong, so the ambiguity is kept.
        for s in ("Lesions were graded as B. Smith (2019) reported a benefit.",
                  "These are sources of B. Smith (2019) reported a benefit."):
            self.assertEqual(self._bound(s, _SMITH), ([None], 1), s)


if __name__ == "__main__":
    unittest.main()
