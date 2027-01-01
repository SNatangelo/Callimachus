#!/usr/bin/env python3
# tests/test_parse_note_back_references.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Humanities and Chicago notes: which ones inherit an earlier work, and which do not."""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse.footnote_cross_references import cross_reference_map

RECK = ("Martin Reck, Delvys Rodríguez-Abreu, and Andrew G. Robinson, “Pembrolizumab versus "
        "Chemotherapy for PD-L1–Positive Non–Small-Cell Lung Cancer,” New England Journal of "
        "Medicine 375, no. 19 (2016): 1823–33.")
BORGHAEI = ("Hossein Borghaei, Luis Paz-Ares, and Leora Horn, “Nivolumab versus Docetaxel in "
            "Advanced Nonsquamous Non–Small-Cell Lung Cancer,” New England Journal of Medicine "
            "373, no. 17 (2015): 1627–39.")
GINZBURG = ("C. Ginzburg, Il formaggio e i vermi. Il cosmo di un mugnaio del '500, Einaudi, "
            "Torino 1976, p. 12.")


def _map(*notes):
    refs = [{"id": f"r{i}", "ref_number": i, "raw_entry": raw} for i, raw in enumerate(notes, 1)]
    return cross_reference_map(refs)


def _last(*notes):
    return _map(*notes).get(f"r{len(notes)}")


class TestSignalledAndHumanitiesPointers(unittest.TestCase):

    def test_a_signal_or_humanities_form_inherits_the_note_before(self):
        for raw in ("Cf. ibid., 1830.", "Compare ibid.", "But see id.", "See, for example, ibid., 1923.",
                    "See, e.g., id.", "Accord id.", "But cf. id.", "See generally id. at 4.",
                    "See also, e.g., ibid.", "Cf. id. § 5.", "Cfr. ibid., p. 3.", "Ivi, p. 12.",
                    "Ivi.", "Cfr. ivi, pp. 12-15.", "Idem, p. 12.", "Ead., p. 45.", "Eadem, 47-49.",
                    "Id. at 47", "Id., p. 47", "Id., 47-49", "Ibid., 47", "Id., art. 5.",
                    "Id., Art. 5.", "Id., Annex II.", "Id., Preamble.", "Id., III, 4.",
                    "Id., Separate Opinion of Judge Weeramantry.",
                    "Id., Declaration of Judge Koroma.", "Id., Judgment of 27 June 1986, p. 14.", "Ibid, Judge Weeramantry, p. 4."):
            with self.subTest(raw=raw):
                self.assertEqual((_last(RECK, raw) or (None,))[0], "r1")

    def test_the_page_of_ivi_and_idem_is_the_pinpoint(self):
        self.assertEqual(_last(GINZBURG, "Ivi, p. 12."), ("r1", "12"))
        self.assertEqual(_last(GINZBURG, "Ead., p. 45."), ("r1", "45"))

    def test_other_text_stays_a_source_of_its_own(self):
        for raw in ("Ivi, Miti emblemi spie, Einaudi, Torino 1986.", "Ivi Bronwen, Essays, 2001.",
                    "Idem.", "Idem, Miti emblemi spie, p. 3.", "Compare id. with United Nations Charter.",
                    "Cf. ibid.; Brownlie, Principles of International Law 5."):
            with self.subTest(raw=raw):
                self.assertIsNone(_last(RECK, raw))


class TestIdemNamesAnotherWork(unittest.TestCase):
    """"Id." in the sense of "idem": the same author, another work."""

    def test_a_new_title_after_id_is_not_a_back_reference(self):
        for raw in (
                "Id., Miti emblemi spie. Morfologia e storia, Einaudi, Torino 1986, p. 158.",
                "Id., Storia notturna. Una decifrazione del sabba, Torino, Einaudi, 1989.",
                "Id., Spie. Radici di un paradigma, in Crisi della ragione, Einaudi, Torino 1979.",
                "Id., Le fil et les traces. Vrai faux fictif, Verdier, Lagrasse 2010, p. 23.",
                "Id., Clues, Myths, and the Historical Method, Baltimore 1989.",
                "Ibid.; Id., Rapporti di forza. Storia, retorica, prova, Milano 2000, p. 51.",
                "ID., “Spie”, p. 5.", "Id., The Concept of Law, Oxford 1961, p. 5.",
                "Ibid; see also Brownlie, Principles of Public International Law 5.",
                "Id., Miti emblemi spie (forthcoming).",
                "Id., Miti emblemi spie, in press.", "Id., Spie, Quaderni storici 14, 56-80.",
                "Id., The Comedy of the Commons, 53 U. Chi. L. Rev. 711."):
            with self.subTest(raw=raw):
                self.assertIsNone(_last(GINZBURG, raw))

    def test_legal_pinpoints_and_prose_after_id_still_point_back(self):
        for raw in (
                "Id., Grand Chamber, para 5.", "Id., The Court noted that the right is not absolute.",
                "Id., The Court noted in 1986 that the rule applied.", "Id., Judgment of 5 May 2010, para 3.",
                "Id., Judgment, 2010.", "Id., Grand Chamber, p. 12.", "Id., Annex II, p. 4.",
                "Id., Art. 5, para 2.", "Id., Merits, § 14, p. 22.", "Id., The Manual clarifies this right.",
                "Id., Decision of May 2010.", "Id., “[T]he right is not absolute.”",
                "Id., Reasoning of the majority.", "Ibid.; Judgment, 2010.",
                # A second work after the semicolon: the note still points back, as before.
                "Ibid.; Brownlie, Principles of Public International Law, Oxford 2008, p. 5.",
                # A page or a year alone does not name another work.
                "Id., Merits, I.C.J. Reports 1986, p. 14.", "Id., Merits, 1986 I.C.J. Reports 14.",
                "Id., Preliminary Objections, p. 27.", "Id., Counter-Memorial of Nicaragua, p. 12.",
                "Id., Oral Proceedings, CR 2004/1, p. 22.", "Id., Written Statement, p. 5.",
                "Id., Provisional Measures, Order, 1984, p. 169.", "Id., Minutes, Session 1984, p. 4.",
                "Id., Nicaragua, Merits, Judgment, 1986, p. 14.", "Id., Final Report, 2004, p. 12.",
                "Id., Pleadings, ICJ 1984, p. 5.", "Id., Pleadings, Recueil 1984, p. 5.",
                "Id., “Separate Opinion,” p. 5.", "Id., 'Merits', p. 14.", "Id., ‘Judgment’, para. 5.",
                "Id., Pleadings, vol. IV, p. 100.", "Id., Pleadings, Vol 4, 100-120.",
                "Id., Resolution 2, p. 9.", "Id., Miti emblemi spie, p. 3.", "Id., Law's Empire, 1986."):
            with self.subTest(raw=raw):
                self.assertEqual((_last(GINZBURG, raw) or (None,))[0], "r1")

    def test_a_later_ibid_follows_the_new_work(self):
        notes = (GINZBURG, "Id., Miti emblemi spie, Einaudi, Torino 1986.", "Ibid., 160.")
        self.assertEqual(_map(*notes), {"r3": ("r2", None)})


class TestShortForms(unittest.TestCase):

    def test_op_cit_and_short_title_inherit_the_full_note(self):
        self.assertEqual(_last(RECK, BORGHAEI, "Borghaei, Paz-Ares, and Horn, op. cit., 1631."),
                         ("r2", "1631"))
        self.assertEqual(_last(RECK, BORGHAEI,
                               "Reck, Rodríguez-Abreu, and Robinson, “Pembrolizumab versus "
                               "Chemotherapy,” 1827."), ("r1", "1827"))
        self.assertEqual(_last(GINZBURG, RECK, "C. Ginzburg, op. cit., p. 40."), ("r1", "40"))
        self.assertEqual(_last(GINZBURG, RECK, "Cf. Ginzburg, op. cit."), ("r1", None))

    def test_an_ibid_after_a_short_form_reaches_the_full_note(self):
        cmap = _map(RECK, BORGHAEI, "Borghaei, Paz-Ares, and Horn, op. cit., 1631.", "Ibid., 1632.")
        self.assertEqual(cmap["r4"], ("r2", None))

    def test_any_doubt_leaves_the_short_form_alone(self):
        second = "C. Ginzburg, Storia notturna. Una decifrazione del sabba, Einaudi, Torino 1989."
        cases = {
            "no match": (RECK, "Borghaei, Paz-Ares, and Horn, op. cit., 1631."),
            "two works": (GINZBURG, second, "Ginzburg, op. cit., p. 3."),
            "second work as idem": (GINZBURG, "Id., Miti emblemi spie, Torino 1986.",
                                    "Ginzburg, op. cit., p. 3."),
            "second work surname first": (GINZBURG, "Ginzburg C, Miti emblemi spie, Torino 1986.",
                                          "Ginzburg, op. cit., p. 3."),
            "another author": (GINZBURG, "A. Ginzburg, op. cit., p. 3."),
            "one of three authors": (RECK, "Reck, op. cit., 5."),
            "co-author without and": ("C. Ginzburg, A. Prosperi, Giochi di pazienza, Torino 1975.",
                                      "Ginzburg, op. cit., p. 3."),
            "two works in one note": (GINZBURG[:-1] + "; A. Prosperi, Giochi, Torino 1975.",
                                      "Ginzburg, op. cit., p. 3."),
            "other short title": (RECK, "Reck, Rodríguez-Abreu, and Robinson, “Nivolumab,” 5."),
            "two short titles": (RECK, RECK.replace("Lung Cancer,”", "Lung Cancer: Follow-up,”"),
                                 "Reck, Rodríguez-Abreu, and Robinson, “Pembrolizumab,” 5."),
            "a numbered entry": ("J. Smith, “Deep learning for graphs,” in Proc. X, 2018.",
                                 "J. Smith, “Deep learning,” 2019."),
            "full note comes later": ("Ginzburg, op. cit., p. 3.", GINZBURG),
        }
        for name, notes in cases.items():
            with self.subTest(name):
                self.assertNotIn(
                    f"r{1 if name == 'full note comes later' else len(notes)}", _map(*notes))


class TestLongSpaces(unittest.TestCase):
    def test_a_long_run_of_spaces_after_a_signal_is_quick(self):
        start = time.perf_counter()
        _last(GINZBURG, "See" + " " * 4000 + "id.")
        self.assertLess(time.perf_counter() - start, 2)


if __name__ == "__main__":
    unittest.main()
