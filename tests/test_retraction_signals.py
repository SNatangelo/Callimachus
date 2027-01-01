# tests/test_retraction_signals.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic retraction signals read from provider metadata."""
import unittest

from core.resolve.retraction_signals import (
    crossref_is_retraction_notice,
    crossref_marks_retraction,
    crossref_record_retracted,
    europepmc_is_retraction_notice,
    europepmc_marks_retraction,
    europepmc_record_retracted,
    normalise_doi,
    pubmed_is_retraction_notice,
    pubmed_marks_retraction,
    pubmed_record_retracted,
    strip_title_marker,
    title_marks_retraction,
)

BASE = "Effects of drug X on tumour growth in mice"


class StripTitleMarkerTest(unittest.TestCase):
    """The title rule and the identifier-recovery stripping are one rule."""

    def test_markers_are_removed_and_casing_kept(self):
        for title in (
            "REMOVED: " + BASE,
            "Notice of Retraction: " + BASE,
            "Notice of Retraction " + BASE,
            "[RETRACTED] " + BASE,
            BASE + " [RETRACTED]",
            BASE + " (Retracted Article)",
            "Retracted and replaced: " + BASE,
            "RETRACTED – " + BASE,
            "<b>RETRACTED:</b> " + BASE,
            "&lt;b&gt;RETRACTED:&lt;/b&gt; " + BASE,
            "RETRACTED CHAPTER: " + BASE,
            BASE + " – RETRACTED",
        ):
            with self.subTest(title=title):
                self.assertEqual(strip_title_marker(title), BASE)

    def test_unmarked_titles_return_none_and_marker_only_is_empty(self):
        for title in (BASE, "Retracted publications in oncology", "", None, 7):
            with self.subTest(title=title):
                self.assertIsNone(strip_title_marker(title))
        self.assertEqual(strip_title_marker("RETRACTED:"), "")

    def test_marking_and_stripping_agree(self):
        for title in ("RETRACTED. " + BASE, "RETRACTED: " + BASE, BASE, BASE + " (Retraction Notice)"):
            with self.subTest(title=title):
                self.assertEqual(title_marks_retraction(title), strip_title_marker(title) is not None)


class TitleMarksRetractionTest(unittest.TestCase):
    def test_publisher_markers_flag(self):
        for title in (
            "RETRACTED: " + BASE,
            "RETRACTED ARTICLE: " + BASE,
            "Retracted and replaced: " + BASE,
            "WITHDRAWN: " + BASE,
            "WITHDRAWN: Drug X for tumour growth in adults",
            "Notice of Retraction: " + BASE,
            "Notice of Retraction " + BASE,
            "REMOVED: " + BASE,
            "[RETRACTED] " + BASE,
            BASE + " (Retracted Article)",
            BASE + " [RETRACTED].",
            "<b>RETRACTED:</b> " + BASE,
            "  retracted :  " + BASE,
            "RETRACTED—" + BASE,
            "RETRACTED – " + BASE,
            "RETRACTED CHAPTER: " + BASE,
            "TEMPORARY REMOVAL: " + BASE,
            "WITHDRAWN - " + BASE,
            "WITHDRAWN – " + BASE,
            "WITHDRAWN — " + BASE,
            BASE + " - RETRACTED",
            BASE + " – RETRACTED",
            BASE + " — RETRACTED",
            "&lt;b&gt;RETRACTED:&lt;/b&gt; " + BASE,
            "&amp;lt;b&amp;gt;RETRACTED:&amp;lt;/b&amp;gt; " + BASE,
        ):
            with self.subTest(title=title):
                self.assertTrue(title_marks_retraction(title))

    def test_ordinary_titles_do_not_flag(self):
        for title in (
            BASE,
            "Retracted Science and the Retraction Index",
            "Retracted publications in oncology: a systematic review of reasons and citation patterns",
            "Retracted tympanic membranes in children with otitis media: a cohort study",
            "Retraction practices in biomedical journals: a cross-sectional survey",
            "Retraction notice to “" + BASE + "”",
            "Retraction—" + BASE,
            "Notice of Retraction and Replacement. Smith et al. " + BASE,
            "Withdrawn patients in randomised trials",
            "Removed from office: a history",
            "Retracted-membrane imaging in otology",
            "Removed teeth and dental implants",
            BASE + " (Retraction Notice)",
            BASE + " -RETRACTED",
            BASE + "-retracted",
        ):
            with self.subTest(title=title):
                self.assertFalse(title_marks_retraction(title))

    def test_missing_title_does_not_flag(self):
        for title in (None, "", "   ", 42):
            with self.subTest(title=title):
                self.assertFalse(title_marks_retraction(title))


ORIGINAL = "10.1016/S0140-6736(97)11096-0"
NOTICE = "10.1016/S0140-6736(10)60175-4"


def _update(kind, doi, date=None, source="retraction-watch"):
    entry = {"type": kind, "DOI": doi, "source": source}
    if date is not None:
        entry["updated"] = {"date-parts": [list(date)]}
    return entry


def _never(_doi):
    return False


class CrossrefStructuredSignalTest(unittest.TestCase):
    """Shapes taken from the live Crossref records of the Wakefield paper."""

    def test_updated_by_retraction_flags_the_original(self):
        msg = {
            "DOI": ORIGINAL.lower(),
            "relation": {},
            "updated-by": [
                _update("correction", "10.1016/s0140-6736(04)15715-2", (2004, 3, 6)),
                _update("retraction", NOTICE.lower(), (2010, 2, 6)),
            ],
        }
        self.assertTrue(crossref_marks_retraction(msg))
        self.assertTrue(crossref_record_retracted(
            msg, title="Ileal-lymphoid-nodular hyperplasia", dois=(ORIGINAL,), rw_lookup=_never,
        ))

    def test_non_retraction_updates_do_not_flag(self):
        for kind in ("correction", "erratum", "expression_of_concern", "addendum",
                     "new_version", "clarification", "corrigendum"):
            with self.subTest(kind=kind):
                msg = {"DOI": ORIGINAL, "updated-by": [_update(kind, NOTICE, (2010, 1, 1))]}
                self.assertFalse(crossref_marks_retraction(msg))

    def test_withdrawal_and_removal_flag(self):
        for kind in ("withdrawal", "removal", "Retraction", "RETRACTION"):
            with self.subTest(kind=kind):
                msg = {"DOI": ORIGINAL, "updated-by": [_update(kind, NOTICE)]}
                self.assertTrue(crossref_marks_retraction(msg))

    def test_partial_retraction_is_not_a_retraction(self):
        for kind in ("partial_retraction", "partial-retraction", "Partial Retraction"):
            with self.subTest(kind=kind):
                msg = {"DOI": ORIGINAL, "updated-by": [_update(kind, NOTICE)]}
                self.assertFalse(crossref_marks_retraction(msg))
                self.assertFalse(crossref_record_retracted(msg, title="T", dois=(), rw_lookup=_never))

    def test_self_referencing_update_to_flags(self):
        # Retract-in-place deposit: the record updates itself.
        msg = {"DOI": ORIGINAL.lower(), "update-to": [_update("retraction", ORIGINAL)]}
        self.assertTrue(crossref_marks_retraction(msg))
        self.assertFalse(crossref_is_retraction_notice(msg))

    def test_alias_doi_counts_as_own(self):
        msg = {"DOI": "10.1000/new-prefix", "update-to": [_update("retraction", "10.1000/OLD")]}
        self.assertFalse(crossref_marks_retraction(msg))
        self.assertTrue(crossref_marks_retraction(msg, dois=("https://doi.org/10.1000/old",)))

    def test_notice_is_not_the_retracted_work(self):
        notice = {
            "DOI": NOTICE.lower(),
            "title": ["Retracted: Ileal-lymphoid-nodular hyperplasia"],
            "update-to": [_update("retraction", ORIGINAL.lower(), (2010, 2, 6))],
        }
        self.assertFalse(crossref_marks_retraction(notice))
        self.assertTrue(crossref_is_retraction_notice(notice))
        # The Hindawi-style notice title alone does not flag the notice.
        self.assertFalse(crossref_record_retracted(
            notice, title=notice["title"][0], dois=(NOTICE,), rw_lookup=_never,
        ))

    def test_dated_reinstatement_lifts_only_an_earlier_retraction(self):
        lifted = {"DOI": ORIGINAL, "updated-by": [
            _update("retraction", NOTICE, (2010, 2, 6)),
            _update("reinstatement", "10.1000/reinstated", (2012, 1, 1)),
        ]}
        self.assertFalse(crossref_marks_retraction(lifted))
        retracted_again = {"DOI": ORIGINAL, "updated-by": [
            _update("retraction", NOTICE, (2010, 2, 6)),
            _update("reinstatement", "10.1000/reinstated", (2009, 1, 1)),
        ]}
        self.assertTrue(crossref_marks_retraction(retracted_again))
        undated = {"DOI": ORIGINAL, "updated-by": [
            _update("retraction", NOTICE),
            _update("reinstatement", "10.1000/reinstated", (2012, 1, 1)),
        ]}
        self.assertTrue(crossref_marks_retraction(undated))

    def test_retraction_watch_checked_for_requested_and_returned_doi(self):
        asked = []

        def lookup(doi):
            asked.append(doi)
            return doi == "10.1000/requested"

        msg = {"DOI": "10.1000/returned"}
        self.assertTrue(crossref_record_retracted(
            msg, title="Plain title", dois=("10.1000/requested",), rw_lookup=lookup,
        ))
        self.assertIn("10.1000/requested", asked)

    def test_malformed_metadata_never_raises(self):
        for msg in (None, [], "x", {"updated-by": "retraction"}, {"updated-by": [None, 3, "a"]},
                    {"updated-by": [{"type": 5, "DOI": None}]},
                    {"update-to": [{"type": "retraction"}]},
                    {"updated-by": [{"type": "retraction", "updated": {"date-parts": "2010"}}]},
                    {"DOI": 12, "update-to": [{"type": "retraction", "DOI": ["x"]}]}):
            with self.subTest(msg=msg):
                crossref_marks_retraction(msg)
                crossref_is_retraction_notice(msg)
                crossref_record_retracted(msg, title=None, dois=(None, 7), rw_lookup=_never)

    def test_notice_naming_another_doi_is_not_flagged_by_its_title(self):
        for kind in ("expression_of_concern", "retraction", "partial_retraction",
                     "withdrawal", "removal", "reinstatement", "Expression of Concern"):
            with self.subTest(kind=kind):
                msg = {"DOI": NOTICE, "update-to": [_update(kind, ORIGINAL)]}
                self.assertTrue(crossref_is_retraction_notice(msg))
                self.assertFalse(crossref_record_retracted(
                    msg, title="Retracted: " + BASE, dois=(NOTICE,), rw_lookup=_never,
                ))

    def test_notice_naming_no_target_is_not_flagged_by_its_title(self):
        msg = {"DOI": NOTICE, "update-to": [{"type": "retraction"}]}
        self.assertTrue(crossref_is_retraction_notice(msg))
        self.assertFalse(crossref_record_retracted(
            msg, title="RETRACTED: " + BASE, dois=(), rw_lookup=_never,
        ))

    def test_self_update_does_not_suppress_the_title_rule(self):
        msg = {"DOI": ORIGINAL, "update-to": [_update("correction", ORIGINAL)]}
        self.assertFalse(crossref_is_retraction_notice(msg))
        self.assertTrue(crossref_record_retracted(
            msg, title="Retracted: " + BASE, dois=(), rw_lookup=_never,
        ))

    def test_record_without_update_to_and_retracted_title_stays_flagged(self):
        # No deterministic signal separates such a notice from a retracted
        # work, so the verdict fails toward flagging.
        msg = {"DOI": NOTICE}
        self.assertFalse(crossref_is_retraction_notice(msg))
        self.assertTrue(crossref_record_retracted(
            msg, title="Retracted: " + BASE, dois=(), rw_lookup=_never,
        ))

    def test_retraction_watch_source_in_updated_by_is_read(self):
        # Crossref's production API merges Retraction Watch data as updated-by.
        msg = {"DOI": ORIGINAL, "updated-by": [
            {"type": "retraction", "DOI": NOTICE, "source": "retraction-watch",
             "label": "Retraction", "updated": {"date-parts": [[2010, 2, 6]]}},
        ]}
        self.assertTrue(crossref_marks_retraction(msg))

    def test_reinstated_record_is_not_reflagged_by_its_title(self):
        lifted = {"DOI": ORIGINAL, "updated-by": [
            _update("retraction", NOTICE, (2010, 2, 6)),
            _update("reinstatement", "10.1000/reinstated", (2012, 1, 1)),
        ]}
        self.assertFalse(crossref_record_retracted(
            lifted, title="RETRACTED: " + BASE, dois=(), rw_lookup=_never,
        ))
        # Retraction Watch is still consulted afterwards.
        self.assertTrue(crossref_record_retracted(
            lifted, title="RETRACTED: " + BASE, dois=(), rw_lookup=lambda _d: True,
        ))

    def test_reinstatement_must_be_provably_later(self):
        def verdict(retraction, reinstatement):
            return crossref_marks_retraction({"DOI": ORIGINAL, "updated-by": [
                _update("retraction", NOTICE, retraction),
                _update("reinstatement", "10.1000/reinstated", reinstatement),
            ]})

        self.assertTrue(verdict((2019,), (2019, 6)))
        self.assertTrue(verdict((2019, 6), (2019,)))
        self.assertTrue(verdict((2019, 6), (2019, 6)))
        self.assertTrue(verdict((2019, 6), (2019, 6, 20)))
        self.assertTrue(verdict((2019, 6, 20), (2019, 6)))
        self.assertTrue(verdict((2019, 6, 20), (2019, 6, 20)))
        self.assertTrue(verdict((2019, 6, 20), (2019, 6, 19)))
        self.assertFalse(verdict((2019,), (2020,)))
        self.assertFalse(verdict((2019, 6), (2019, 7)))
        self.assertFalse(verdict((2019, 6, 20), (2019, 6, 21)))
        self.assertFalse(verdict((2019, 12, 31), (2020,)))

    def test_title_marker_still_flags_without_structured_data(self):
        self.assertTrue(crossref_record_retracted(
            {"DOI": ORIGINAL}, title="RETRACTED: " + BASE, dois=(), rw_lookup=_never,
        ))


class RetractedCorrectionTitleMarkerTest(unittest.TestCase):
    """Only a notice-type update-to suppresses the "RETRACTED:" title marker."""

    def test_retracted_correction_with_marker_title_is_retracted(self):
        msg = {"DOI": NOTICE, "update-to": [_update("correction", ORIGINAL)]}
        self.assertFalse(crossref_is_retraction_notice(msg))
        self.assertTrue(crossref_record_retracted(
            msg, title="RETRACTED: Correction to " + BASE, dois=(NOTICE,), rw_lookup=_never,
        ))

    def test_non_notice_update_types_do_not_suppress_the_marker(self):
        for kind in ("correction", "erratum", "addendum", "comment", "clarification",
                     "corrigendum", "new_version", "new_edition", "something_new", "", None, 5):
            with self.subTest(kind=kind):
                msg = {"DOI": NOTICE, "update-to": [{"type": kind, "DOI": ORIGINAL}]}
                self.assertFalse(crossref_is_retraction_notice(msg))
                self.assertTrue(crossref_record_retracted(
                    msg, title="RETRACTED: " + BASE, dois=(), rw_lookup=_never,
                ))

    def test_blank_type_update_to_without_target_plus_marker_is_retracted(self):
        msg = {"DOI": NOTICE, "update-to": [{"type": "  "}, {"DOI": ORIGINAL}]}
        self.assertFalse(crossref_is_retraction_notice(msg))
        self.assertTrue(crossref_record_retracted(
            msg, title="Retracted: " + BASE, dois=(), rw_lookup=_never,
        ))

    def test_retraction_notice_titled_retracted_is_not_retracted(self):
        msg = {"DOI": NOTICE, "update-to": [_update("retraction", ORIGINAL)]}
        self.assertTrue(crossref_is_retraction_notice(msg))
        self.assertFalse(crossref_record_retracted(
            msg, title="Retracted: " + BASE, dois=(NOTICE,), rw_lookup=_never,
        ))

    def test_expression_of_concern_notice_titled_retracted_is_not_retracted(self):
        for kind in ("expression_of_concern", "Expression-of-Concern", "expression of concern"):
            with self.subTest(kind=kind):
                msg = {"DOI": NOTICE, "update-to": [_update(kind, ORIGINAL)]}
                self.assertTrue(crossref_is_retraction_notice(msg))
                self.assertFalse(crossref_record_retracted(
                    msg, title="Retracted: " + BASE, dois=(NOTICE,), rw_lookup=_never,
                ))

    def test_a_notice_type_entry_among_other_entries_still_makes_a_notice(self):
        msg = {"DOI": NOTICE, "update-to": [
            _update("correction", ORIGINAL), _update("retraction", ORIGINAL),
        ]}
        self.assertTrue(crossref_is_retraction_notice(msg))


class NormaliseDoiTest(unittest.TestCase):
    def test_forms_reduce_to_the_same_key(self):
        angle = "10.1002/(sici)1097-0215(19980330)76:1<154::aid-ijc24>3.0.co;2-b"
        self.assertEqual(
            normalise_doi("10.1002/(SICI)1097-0215(19980330)76:1%3C154::AID-IJC24%3E3.0.CO;2-B"), angle,
        )
        self.assertEqual(normalise_doi("DOI: 10.1/X"), "10.1/x")
        self.assertEqual(normalise_doi("doi:10.1/x"), "10.1/x")
        self.assertEqual(normalise_doi("https://doi.org/10.1/x?nosfx=y"), "10.1/x")
        self.assertEqual(normalise_doi("https://dx.doi.org/10.1/x#sec1"), "10.1/x")
        self.assertEqual(normalise_doi("https://doi.org/10.1/x/"), "10.1/x")

    def test_sici_url_form_keeps_its_trailing_hash_check_character(self):
        bare = "10.1002/(SICI)1097-4636(199706)35:4<425::AID-JBM3>3.0.CO;2-#"
        key = normalise_doi(bare)
        self.assertTrue(key.endswith("2-#"))
        self.assertEqual(normalise_doi("https://doi.org/" + bare), key)
        self.assertEqual(normalise_doi("http://dx.doi.org/" + bare), key)
        self.assertEqual(normalise_doi("doi.org/" + bare), key)
        self.assertEqual(normalise_doi("https://doi.org/" + bare.replace("<", "%3C").replace(">", "%3E")), key)

    def test_url_form_still_loses_a_real_fragment_or_query(self):
        self.assertEqual(normalise_doi("https://doi.org/10.1/x#frag"), "10.1/x")
        self.assertEqual(normalise_doi("https://doi.org/10.1/x?a=b"), "10.1/x")
        self.assertEqual(normalise_doi("https://doi.org/10.1/x?a=b#frag"), "10.1/x")
        self.assertEqual(normalise_doi("https://doi.org/10.1/x#a#"), "10.1/x")
        bare = "10.1002/(SICI)1097-4636(199706)35:4<425::AID-JBM3>3.0.CO;2-#"
        self.assertEqual(normalise_doi("https://doi.org/" + bare + "#frag"),
                         normalise_doi(bare[:-1]))

    def test_sici_check_hash_survives_a_query_string(self):
        bare = "10.1002/(SICI)1097-4636(199706)35:4<425::AID-JBM3>3.0.CO;2-#"
        key = normalise_doi(bare)
        self.assertTrue(key.endswith("2-#"))
        self.assertEqual(normalise_doi("https://doi.org/" + bare + "?utm=x"), key)
        self.assertEqual(normalise_doi("https://doi.org/" + bare + "?"), key)

    def test_a_dangling_hash_is_dropped_from_a_url_form_that_is_not_sici(self):
        self.assertEqual(normalise_doi("https://doi.org/10.1000/x#"), "10.1000/x")
        self.assertEqual(normalise_doi("https://doi.org/10.1000/x?a=1#"), "10.1000/x")
        self.assertEqual(normalise_doi("10.1000/x#"), "10.1000/x#")  # bare form keeps it
        encoded = "10.1002/%28SICI%291097-4636%28199706%2935:4%3C425::AID-JBM3%3E3.0.CO;2-#"
        self.assertTrue(normalise_doi("https://doi.org/" + encoded).endswith("2-#"))

    def test_a_sici_shaped_doi_without_the_sici_token_keeps_its_check_hash(self):
        bare = "10.1002/1521-3773(20010316)40:6<1046::AID-ANIE1046>3.0.CO;2-#"
        key = normalise_doi(bare)
        self.assertTrue(key.endswith("2-#"))
        self.assertEqual(normalise_doi("https://doi.org/" + bare), key)
        self.assertEqual(normalise_doi("https://doi.org/" + bare + "?x=1"), key)

    def test_only_the_check_character_position_keeps_a_dangling_hash(self):
        sici = "10.1002/(SICI)1097-4636(199706)35:4<425::AID-JBM3>3.0.CO;2-"
        self.assertEqual(normalise_doi("https://doi.org/" + sici + "X#"), (sici + "X").lower())
        self.assertEqual(normalise_doi("https://doi.org/" + sici + "Q/more#"), (sici + "q/more").lower())
        self.assertEqual(normalise_doi("https://doi.org/10.1000/v3.0.CO;2-#"), "10.1000/v3.0.co;2-")
        self.assertEqual(normalise_doi("https://doi.org/10.1000/abc;2-#"), "10.1000/abc;2-")

    def test_the_sici_token_alone_does_not_keep_a_dangling_hash(self):
        self.assertEqual(normalise_doi("https://doi.org/10.1000/x%28sici%29#"), "10.1000/x(sici)")
        self.assertEqual(normalise_doi("https://doi.org/10.1000/(SICI)note#"), "10.1000/(sici)note")

    def test_url_form_drops_a_bare_trailing_query_mark(self):
        self.assertEqual(normalise_doi("https://doi.org/10.1/abc?"), "10.1/abc")
        self.assertEqual(normalise_doi("doi.org/10.1/abc?#"), "10.1/abc")
        self.assertEqual(normalise_doi("10.1/abc?"), "10.1/abc?")

    def test_percent_encoded_hash_is_unchanged(self):
        self.assertEqual(normalise_doi("https://doi.org/10.1/x%23"), "10.1/x#")
        self.assertEqual(normalise_doi("https://doi.org/10.1/x%23y"), "10.1/x#y")
        self.assertEqual(normalise_doi("10.1/x%23"), "10.1/x#")

    def test_bare_doi_keeps_query_characters_and_trailing_period(self):
        self.assertEqual(normalise_doi("10.1/x#y"), "10.1/x#y")
        self.assertEqual(normalise_doi("10.1/x."), "10.1/x.")


class PubmedSignalTest(unittest.TestCase):
    def test_structured_retraction_flags(self):
        self.assertTrue(pubmed_marks_retraction(["Journal Article", "Retracted Publication"], []))
        for kind in ("RetractionIn", "Retraction In", "RetractedandRepublishedIn", "retractionin"):
            with self.subTest(kind=kind):
                self.assertTrue(pubmed_marks_retraction([], [kind]))

    def test_other_references_do_not_flag(self):
        self.assertFalse(pubmed_marks_retraction(
            ["Journal Article"], ["ErratumIn", "CommentIn", "PartialRetractionIn", "RetractionOf"],
        ))

    def test_notice_signals(self):
        self.assertTrue(pubmed_is_retraction_notice(["Retraction of Publication"], []))
        for kind in ("RetractionOf", "PartialRetractionOf"):
            with self.subTest(kind=kind):
                self.assertTrue(pubmed_is_retraction_notice([], [kind]))
        self.assertFalse(pubmed_is_retraction_notice(["Journal Article"], ["RetractionIn"]))

    def test_record_verdict_orders_structure_then_title_unless_notice(self):
        self.assertTrue(pubmed_record_retracted(["Retracted Publication"], [], title=BASE))
        self.assertTrue(pubmed_record_retracted([], [], title="RETRACTED: " + BASE))
        self.assertFalse(pubmed_record_retracted([], [], title=BASE))
        self.assertFalse(pubmed_record_retracted(
            ["Retraction of Publication"], [], title="Retraction: RETRACTED: " + BASE,
        ))
        self.assertFalse(pubmed_record_retracted([], ["RetractionOf"], title="RETRACTED: " + BASE))

    def test_malformed_input_never_raises(self):
        for types in (None, 5, [None, 3], "Retracted Publication"):
            pubmed_marks_retraction(types, types)
            pubmed_is_retraction_notice(types, types)
            pubmed_record_retracted(types, types, title=None)


class EuropePmcStructuredSignalTest(unittest.TestCase):
    def test_retracted_publication_type_flags(self):
        rec = {"pubTypeList": {"pubType": ["Journal Article", "Retracted Publication"]}}
        self.assertTrue(europepmc_marks_retraction(rec))
        self.assertTrue(europepmc_marks_retraction({"pubTypeList": {"pubType": "retracted  publication"}}))

    def test_retraction_comment_flags(self):
        for kind in ("Retraction in", "Retracted and republished in"):
            with self.subTest(kind=kind):
                rec = {"commentCorrectionList": {"commentCorrection": [
                    {"id": "123", "source": "MED", "type": kind},
                ]}}
                self.assertTrue(europepmc_marks_retraction(rec))

    def test_other_comments_do_not_flag(self):
        for kind in ("Erratum in", "Expression of concern in", "Comment in", "Update in"):
            with self.subTest(kind=kind):
                rec = {"commentCorrectionList": {"commentCorrection": {"type": kind}}}
                self.assertFalse(europepmc_marks_retraction(rec))

    def test_partial_retraction_is_not_a_retraction(self):
        rec = {"commentCorrectionList": {"commentCorrection": [{"type": "Partial retraction in"}]}}
        self.assertFalse(europepmc_marks_retraction(rec))

    def test_notice_title_does_not_flag_the_notice(self):
        rec = {"pubTypeList": {"pubType": ["Retraction of Publication"]}}
        self.assertTrue(europepmc_is_retraction_notice(rec))
        self.assertFalse(europepmc_record_retracted(
            rec, title="Retracted: " + BASE, dois=("10.1000/n",), rw_lookup=_never,
        ))

    def test_record_without_signals_falls_back_to_title_and_registry(self):
        self.assertTrue(europepmc_record_retracted(
            {}, title="WITHDRAWN: " + BASE, dois=(), rw_lookup=_never,
        ))
        self.assertTrue(europepmc_record_retracted(
            {}, title=BASE, dois=(None, "10.1000/x"), rw_lookup=lambda d: d == "10.1000/x",
        ))
        self.assertFalse(europepmc_record_retracted({}, title=BASE, dois=(), rw_lookup=_never))

    def test_malformed_records_never_raise(self):
        for rec in (None, [], {"pubTypeList": "x"}, {"pubTypeList": {"pubType": [1, None]}},
                    {"commentCorrectionList": {"commentCorrection": [None, {"type": 3}]}}):
            with self.subTest(rec=rec):
                europepmc_marks_retraction(rec)
                europepmc_is_retraction_notice(rec)


class TitleMarkerCaseSensitivityTest(unittest.TestCase):
    """Dash and period forms count only in capitals; colon forms stay case-insensitive."""

    def test_capitalised_dash_and_period_forms_are_markers(self):
        for title in (
            "WITHDRAWN - " + BASE, "WITHDRAWN – " + BASE, "WITHDRAWN—" + BASE,
            "RETRACTED - " + BASE, "RETRACTED ARTICLE - " + BASE, "RETRACTED CHAPTER – " + BASE,
            BASE + " - RETRACTED", BASE + " – RETRACTED", BASE + " — RETRACTED.",
            "RETRACTED. " + BASE, "RETRACTED ARTICLE. " + BASE,
        ):
            with self.subTest(title=title):
                self.assertTrue(title_marks_retraction(title))
                self.assertIsNotNone(strip_title_marker(title))

    def test_ordinary_case_dash_and_period_forms_are_not_markers(self):
        for title in (
            "Withdrawn - a memoir of a quiet life", "Withdrawn – " + BASE, "withdrawn - " + BASE,
            "Retracted – " + BASE, "Retracted - " + BASE, "retracted — " + BASE,
            "Love - retracted", BASE + " - Retracted", BASE + " – retracted",
            "Retracted. " + BASE, "retracted. " + BASE,
        ):
            with self.subTest(title=title):
                self.assertFalse(title_marks_retraction(title))
                self.assertIsNone(strip_title_marker(title))

    def test_colon_bracket_and_notice_forms_stay_case_insensitive(self):
        for title in (
            "retracted: " + BASE, "Retracted: " + BASE, "Retracted Article: " + BASE,
            "withdrawn: " + BASE, "Withdrawn: " + BASE, "removed: " + BASE,
            "temporary removal: " + BASE, "notice of retraction: " + BASE,
            "[retracted] " + BASE, BASE + " (retracted article)", BASE + " [Retracted]",
        ):
            with self.subTest(title=title):
                self.assertTrue(title_marks_retraction(title))

    def test_stripping_keeps_the_rest_of_the_title(self):
        self.assertEqual(strip_title_marker("WITHDRAWN - " + BASE), BASE)
        self.assertEqual(strip_title_marker(BASE + " - RETRACTED."), BASE)
        self.assertEqual(strip_title_marker("RETRACTED. " + BASE), BASE)


class ReviewFollowUpTest(unittest.TestCase):
    """Regressions found in the area review of the retraction fixes."""

    def test_percent_encoded_capital_lowercases_like_a_literal_one(self):
        self.assertEqual(normalise_doi("10.1000/%41bc"), "10.1000/abc")
        self.assertEqual(normalise_doi("https://doi.org/10.1000/%41bc"), "10.1000/abc")

    def test_comparison_operators_in_a_title_are_not_markup(self):
        self.assertEqual(
            strip_title_marker("RETRACTED: Effect where p &lt; 0.05 and n &gt; 10 hold"),
            "Effect where p < 0.05 and n > 10 hold",
        )
        self.assertEqual(strip_title_marker("RETRACTED: &lt;i&gt;Mus&lt;/i&gt; growth"), "Mus growth")

    def test_retracted_followed_by_a_full_stop_is_a_marker(self):
        self.assertEqual(strip_title_marker("RETRACTED. " + BASE), BASE)
        self.assertFalse(title_marks_retraction("Retracted publications in oncology"))

    def test_a_new_version_of_another_work_is_not_a_notice(self):
        msg = {
            "DOI": "10.1000/v2",
            "update-to": [_update("new_version", "10.1000/v1", source="publisher")],
        }
        self.assertFalse(crossref_is_retraction_notice(msg))
        self.assertTrue(crossref_record_retracted(
            msg, title="RETRACTED: " + BASE, dois=(), rw_lookup=_never,
        ))
        notice = {
            "DOI": "10.1000/n1",
            "update-to": [_update("retraction", "10.1000/v1", source="publisher")],
        }
        self.assertTrue(crossref_is_retraction_notice(notice))


if __name__ == "__main__":
    unittest.main()
