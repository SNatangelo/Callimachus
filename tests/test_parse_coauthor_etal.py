#!/usr/bin/env python3
# tests/test_parse_coauthor_etal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Two works, one first author, one year — told apart by the co-authors named.

APA does not letter a collision it can name its way out of.  Where two entries share
a first author AND a year, the style names co-authors until they differ and cuts the
rest: "(Mackinger, Loschin, & Leibetseder, 2000)" against "(Mackinger, Pachinger, et
al., 2000)".  There is no 2000a/2000b to key on — the co-authors ARE the key, and the
matcher has always known how to use them.

Nothing reached it.  The form belongs to neither co-author branch (the comma blocks
"\\s+et al.", and there is no closing "and X"), so the scan matched nothing across the
whole marker: not a wrong key, no citation at all, and so no orphan either — the
silent kind of miss, the entry simply reported as never cited.  Two more filters sat
behind it: _coauthor_keys read "et al." as "no co-author named" and dropped the one
the style had printed, and the dedup key — (surname, year, suffix), blind to the very
names that distinguish the works — read the second citation of the pair as a repeat
of the first and discarded it.

On 2006-23058-006 (Williams et al., Psychological Bulletin) the three together cost
five references: three Raes and two Mackinger, each cited in plain sight.
"""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import authoryear as ay


def _cites(sentence):
    return [(c["surname"], c["year"], tuple(c["coauthors"]))
            for c in ay.find_intext(sentence)]


# The two Mackinger 2000s the paper cites, and a third that shares their key.
_MACKINGER = [
    {"ay_surname": "mackinger", "ay_year": 2000, "ay_suffix": "", "ref_number": 79,
     "raw_entry": "Mackinger, H. F., Kunz-Dorfer, A., Schneider, B., & Leibetseder, M. M. "
                  "(2000). Episodisches Gedachtnis als Vulnerabilitatsmarker. Zeitschrift, 29, 1."},
    {"ay_surname": "mackinger", "ay_year": 2000, "ay_suffix": "", "ref_number": 82,
     "raw_entry": "Mackinger, H. F., Loschin, G. G., & Leibetseder, M. M. (2000). Prediction "
                  "of postnatal affective changes. European Psychologist, 5, 101."},
    {"ay_surname": "mackinger", "ay_year": 2000, "ay_suffix": "", "ref_number": 83,
     "raw_entry": "Mackinger, H. F., Pachinger, M. M., Leibetseder, M. M., & Fartacek, R. R. "
                  "(2000). Autobiographical memories in women remitted from major depression. "
                  "Journal of Abnormal Psychology, 109, 331-334."},
]


class TestCoauthorRunEndingInEtAl(unittest.TestCase):

    def test_the_hybrid_form_is_read_at_all(self):
        # The regression itself: this yielded NOTHING, so the citation was never seen.
        self.assertEqual(_cites("Studies (Mackinger, Pachinger, et al., 2000) showed x."),
                         [("mackinger", 2000, ("pachinger",))])

    def test_the_named_co_authors_survive_the_et_al(self):
        # "et al." ends the named run; it does not erase the names before it.
        self.assertEqual(
            _cites("Evidence (Raes, Hermans, Williams, Demyttenaere, et al., 2005) is clear."),
            [("raes", 2005, ("hermans", "williams", "demyttenaere"))])

    def test_narrative_hybrid(self):
        self.assertEqual(
            _cites("Raes, Hermans, Williams, Brunfaut, et al. (2006) reported y."),
            [("raes", 2006, ("hermans", "williams", "brunfaut"))])

    def test_plain_et_al_still_names_no_co_author(self):
        # The form that always worked: nothing precedes "et al." but the key itself.
        self.assertEqual(_cites("Studies (Mackinger et al., 2000) showed x."),
                         [("mackinger", 2000, ())])

    def test_a_closing_and_x_list_is_untouched(self):
        self.assertEqual(_cites("Studies (Mackinger, Loschin, & Leibetseder, 2000) showed x."),
                         [("mackinger", 2000, ("loschin", "leibetseder"))])


class TestBothWorksSurviveTheDedup(unittest.TestCase):

    def test_one_group_two_works_on_the_same_key(self):
        # Same surname, same year, different works: two citations, not one.  The dedup
        # kept only the first while the co-authors were outside its key.
        self.assertEqual(
            _cites("Studies (Mackinger, Loschin, & Leibetseder, 2000; "
                   "Mackinger, Pachinger, et al., 2000) showed x."),
            [("mackinger", 2000, ("loschin", "leibetseder")),
             ("mackinger", 2000, ("pachinger",))])

    def test_a_true_repeat_is_still_deduped(self):
        # The dedup's own job survives: the same work twice in one sentence is one cite.
        self.assertEqual(
            _cites("Studies (Mackinger et al., 2000) and again (Mackinger et al., 2000)."),
            [("mackinger", 2000, ())])


class TestTheCitesReachTheirOwnEntries(unittest.TestCase):

    def setUp(self):
        self.by_sy = ay.build_index(_MACKINGER)

    def _match(self, sentence):
        cites = ay.find_intext(sentence)
        return [(ay.match(c, self.by_sy)[0],
                 getattr(ay.match(c, self.by_sy)[1], "get", lambda _k: None)("ref_number"))
                for c in cites]

    def test_each_co_author_selects_its_own_entry(self):
        # Three entries on (mackinger, 2000); the named co-author picks one each time.
        self.assertEqual(
            self._match("Studies (Mackinger, Loschin, & Leibetseder, 2000; "
                        "Mackinger, Pachinger, et al., 2000) showed x."),
            [("unique", 82), ("unique", 83)])

    def test_a_bare_et_al_names_nobody_and_stays_ambiguous(self):
        # No co-author, three candidates of three authors or more: not ours to pick.
        verdict, _ = ay.match(ay.find_intext("Studies (Mackinger et al., 2000) showed.")[0],
                              self.by_sy)
        self.assertEqual(verdict, "ambiguous")


class TestInPressIsNotAloneInItsParenthetical(unittest.TestCase):
    """A ';' bounds a citation exactly as the parens do.

    Anchored on '(' and ')' themselves, the no-year scan could only read a group that
    held one citation and nothing else — so a pair of in-press works cited together,
    and an instrument named before the cite, both went unread."""

    def _noyear(self, sentence):
        return [c["surname"] for c in ay.find_intext(sentence) if c["year"] == ay.NOYEAR]

    def test_second_in_press_cite_of_a_group(self):
        self.assertEqual(
            self._noyear("effects in those with prior depression (Crane et al., in press; "
                         "Spinhoven et al., in press); and more."),
            ["crane", "spinhoven"])

    def test_in_press_cite_after_prose_in_its_group(self):
        self.assertEqual(
            self._noyear("experiential avoidance (Acceptance and Action Questionnaire; "
                         "Hayes et al., in press) was measured."),
            ["hayes"])

    def test_the_lone_parenthetical_still_reads(self):
        self.assertEqual(
            self._noyear("as found before (Crane, Barnhofer, & Williams, in press)."),
            ["crane"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
