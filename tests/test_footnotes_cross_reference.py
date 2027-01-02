#!/usr/bin/env python3
# tests/test_footnotes_cross_reference.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A law-review footnote apparatus is full of notes that are not sources.

"Id. at 96." means "the immediately preceding note, pinpoint 96".  "Lauterpacht,
supra note 1, at 331." means "the note numbered 1, pinpoint 331".  On
7-135-krishnamurthy roughly 84 of 418 notes are back-references like these — sent
to web resolution as if they were standalone sources, they fail and surface as
"unverified".  The eventual fix (a later phase) makes such a note INHERIT its
antecedent's resolution instead of being resolved on its own.

This module tests only the pure map that phase depends on:
``cross_reference_map(references) -> {ref_id: (target_ref_id, pinpoint)}``.  It
does not touch resolve/verify/parse — a note's classification and chain-walk are
exercised directly against hand-built reference dicts, the same shape
``build_note_references`` produces.
"""

from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import footnotes as fn
from core.parse import reference_readers as rr
from core.parse.reference_readers import bluebook as bb


def _ref(id_, ref_number, raw_entry):
    """A minimal reference dict, the shape build_note_references emits."""
    return {"id": id_, "ref_number": ref_number, "raw_entry": raw_entry}


class TestIdAndSupraPointAtTheirAntecedent(unittest.TestCase):
    """The two basic forms: "Id." (previous note) and "supra note K" (note K)."""

    def test_id_points_at_the_immediately_preceding_note(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                           "L. Rev. 1621 (2018)."),
            _ref("r2", 2, "Id. at 96."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {"r2": ("r1", "96")})
        # Pure: no ref dict is mutated.
        self.assertNotIn("cross_reference", refs[1])

    def test_supra_note_k_points_at_the_note_numbered_k(self):
        refs = [
            _ref("r1", 1, "Lauterpacht, H. The Function of Law in the "
                           "International Community (1933)."),
            _ref("r2", 2, "Some intervening real source. Journal 2 (2010)."),
            _ref("r3", 3, "Lauterpacht, supra note 1, at 331."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {"r3": ("r1", "331")})

    def test_a_real_source_note_is_not_in_the_map(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                           "L. Rev. 1621 (2018)."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_ibid_is_treated_like_id(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Ibid. at 96."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {"r2": ("r1", "96")})

    def test_id_inherits_the_previous_reference_when_a_number_is_unlisted(self):
        refs = [
            _ref("r8", 8, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r10", 10, "Id. at 96."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {"r10": ("r8", "96")})


class TestLeadingSeeSignalsAreStripped(unittest.TestCase):
    """"See id." and "See also X, supra note K" carry a citation signal in front,
    which must not stop the note from being recognised as a cross-reference."""

    def test_see_id_is_recognized(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "See id."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {"r2": ("r1", None)})

    def test_see_also_supra_note_is_recognized(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Some other real source. Journal (2019)."),
            _ref("r3", 3, "See also Frischmann, supra note 1."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {"r3": ("r1", None)})


class TestChainsAreFollowedToTheRealNote(unittest.TestCase):
    """The immediate antecedent may itself be a cross-reference; the map must
    resolve all the way to the final real (non-cross-reference) note."""

    def test_id_chain_resolves_to_the_real_note(self):
        # r1 real, r2 "Id." (-> r1), r3 "Id. at 50" (-> r2 -> r1).
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Id."),
            _ref("r3", 3, "Id. at 50."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap["r2"], ("r1", None))
        self.assertEqual(cmap["r3"], ("r1", "50"))

    def test_supra_note_k_where_k_is_itself_id_follows_through(self):
        # r1 real, r2 "Id." (-> r1), r3 real, r4 "supra note 2, at 12" (-> r2 -> r1).
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Id."),
            _ref("r3", 3, "Some other real source. Journal (2019)."),
            _ref("r4", 4, "supra note 2, at 12."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap["r4"], ("r1", "12"))


class TestPinpointExtraction(unittest.TestCase):
    """The pinpoint belongs to the CITING note, not the target."""

    def test_single_page_pinpoint(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Id. at 96."),
        ]
        self.assertEqual(fn.cross_reference_map(refs)["r2"][1], "96")

    def test_page_range_pinpoint(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Id. at 90-91."),
        ]
        self.assertEqual(fn.cross_reference_map(refs)["r2"][1], "90-91")

    def test_comma_separated_pinpoint_list(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Id. at 138, 145."),
        ]
        self.assertEqual(fn.cross_reference_map(refs)["r2"][1], "138, 145")

    def test_no_pinpoint_is_none(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "Id."),
        ]
        self.assertIsNone(fn.cross_reference_map(refs)["r2"][1])


class TestUnresolvableCrossReferencesAreOmitted(unittest.TestCase):
    """A back-reference with no valid antecedent is genuinely unresolvable, so it
    is left OUT of the map for the normal pipeline to handle as-is."""

    def test_id_as_the_first_note_has_no_antecedent(self):
        refs = [_ref("r1", 1, "Id.")]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_supra_note_with_no_matching_ref_number_is_omitted(self):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, "See Frischmann, supra note 999."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_a_cycle_is_omitted_and_does_not_hang(self):
        # r1 "Id." pointing (by position) at r2, r2 "Id." pointing at r1: neither
        # can ever reach a real note.  Must terminate, not loop forever.
        refs = [
            _ref("r1", 1, "supra note 2."),
            _ref("r2", 2, "supra note 1."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {})

    def test_id_and_supra_do_not_inherit_a_multi_source_footnote(self):
        multi = _ref("r1", 1, "Compare two complete sources.")
        multi["_footnote_projection"] = {"role": "parent", "source_count": 2}
        refs = [
            multi,
            _ref("r2", 2, "Id. at 5."),
            _ref("r3", 3, "See Author, supra note 1."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_single_source_footnote_remains_a_valid_antecedent(self):
        single = _ref("r1", 1, "Author, A Source (2020).")
        single["_footnote_projection"] = {"role": "parent", "source_count": 1}
        self.assertEqual(
            fn.cross_reference_map([single, _ref("r2", 2, "Id. at 5.")]),
            {"r2": ("r1", "5")},
        )

    def test_manual_multi_source_projection_is_not_an_id_antecedent(self):
        refs = [
            _ref("r93", 93, "Author, Earlier Source (2019)."),
            {**_ref("child-a", 97, "First manual source."),
             "_manual_parse": {"note_number": 94, "source_count": 2}},
            {**_ref("child-b", 98, "Second manual source."),
             "_manual_parse": {"note_number": 94, "source_count": 2}},
            _ref("r95", 95, "Id. at 5."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {})


class TestOrderingIsByRefNumberNotListPosition(unittest.TestCase):
    """The function must be robust to references being passed out of note order,
    resolving "Id." by ref_number order rather than by list position."""

    def test_out_of_order_input_still_resolves_id_to_the_true_previous_note(self):
        refs = [
            _ref("r2", 2, "Id. at 5."),
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
        ]
        cmap = fn.cross_reference_map(refs)
        self.assertEqual(cmap, {"r2": ("r1", "5")})


class TestIdCarriesPinpointsAndCommentary(unittest.TestCase):
    """"Id." is rarely alone on the line.

    Anchoring the whole entry on "Id. at <page>" recognised only the barest form.
    Every richer one — a pinpoint that is not a page, a parenthetical, the author's
    own commentary running on after the back-reference — fell through and was
    resolved as a source of its own, which it is not.  44 notes in
    7-135-krishnamurthy and 14 in GroJIL are of these shapes.
    """

    def _antecedent_of(self, raw):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, raw),
        ]
        return fn.cross_reference_map(refs).get("r2", (None, None))[0]

    def test_non_page_pinpoints(self):
        for raw in ("Id. art. 38.", "Id. art. 34(2).", "Id. art. 1, § 1.",
                    "Id. ¶ 12.", "Ibid para 272", "Ibid art 5.13.", "Ibid 130"):
            with self.subTest(raw=raw):
                self.assertEqual(self._antecedent_of(raw), "r1")

    def test_trailing_parenthetical(self):
        self.assertEqual(self._antecedent_of("Id. at 12, 14 (emphasis added)."), "r1")
        self.assertEqual(self._antecedent_of("Ibid (emphasis original)."), "r1")

    def test_commentary_after_the_back_reference(self):
        self.assertEqual(self._antecedent_of(
            "Id. at 13. The Manual clarifies that this right is subject to any "
            "treaty or customary international law restrictions."), "r1")

    def test_a_year_in_running_prose_is_not_a_new_citation(self):
        """A date inside the author's commentary must not cost the inheritance."""
        self.assertEqual(self._antecedent_of(
            "Id. at 327. The Congress of Paris reflected the settlement of the "
            "Crimean War of 1853-1856, fought mostly between Russia and the "
            "European Great Powers."), "r1")


class TestANoteThatAlsoCitesANewSourceIsNotAPureBackReference(unittest.TestCase):
    """A back-reference may be followed by a genuinely new citation.

    "Ibid. See also UNCTAD, ... (United Nations, 2000) 1." carries a source that
    still has to be resolved on its own.  Treating the note as a pure
    back-reference would silently drop it, so a bracketed year, a URL or a further
    "supra note" in the tail leaves the note a source of its own — the direction
    that predates this check and the safe one.
    """

    def _is_cross_reference(self, raw):
        refs = [
            _ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
            _ref("r2", 2, raw),
        ]
        return "r2" in fn.cross_reference_map(refs)

    def test_bracketed_year_in_the_tail_blocks_inheritance(self):
        self.assertFalse(self._is_cross_reference(
            "Ibid. See also UNCTAD, International Investment Agreements: "
            "Flexibility for Development (United Nations, 2000) 1."))
        self.assertFalse(self._is_cross_reference(
            "Ibid. International Health Regulations (3edn, World Health "
            "Organisation 2005) art 2, for example, stated that ..."))

    def test_url_in_the_tail_blocks_inheritance(self):
        self.assertFalse(self._is_cross_reference(
            "Id. at 4. See also Access Now, https://www.accessnow.org/keepiton."))

    def test_an_oscola_note_pointer_is_not_a_new_source(self):
        """"(n 39)" points back at footnote 39; it introduces nothing."""
        self.assertTrue(self._is_cross_reference(
            "Ibid 3. See also World Health Organisation (n 39) 21."))


class TestNoteSpanPointers(unittest.TestCase):
    """"See supra notes K-M and accompanying text." — plural, and often forward.

    These name no source of their own.  The singular "supra note K" rule never
    matched the plural form, so each was resolved as a standalone work and failed:
    seven such notes in one law-review paper alone.  They inherit from the FIRST
    note of the span, which is where the real sources are.
    """

    def test_supra_note_span_points_at_the_first_note_of_the_span(self):
        refs = [
            _ref("r1", 291, "Frischmann, The Internet as Infrastructure, 39 Cardozo "
                            "L. Rev. 1621 (2018)."),
            _ref("r2", 292, "Another real source, Journal 2 (2010)."),
            _ref("r3", 329, "See supra notes 291-294 and accompanying text."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {"r3": ("r1", None)})

    def test_infra_note_span_resolves_through_the_same_map(self):
        """"infra" points forward; the lookup is by note number, not by direction."""
        refs = [
            _ref("r1", 117, "See infra notes 130-137 and accompanying text."),
            _ref("r2", 130, "Blake Reid, Internet Architecture and Disability, "
                            "95 Ind. L.J. 591 (2020)."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {"r1": ("r2", None)})

    def test_a_real_citation_mentioning_a_span_keeps_its_own_resolution(self):
        """The guard the anchoring exists for: the pointer is trailing commentary.

        Anchored matching is what keeps this note a source of its own; a mid-entry
        search would swallow it and lose a resolvable article.
        """
        refs = [
            _ref("r1", 40, "Some earlier real source, Journal 1 (2015)."),
            _ref("r2", 89, "See Blake Reid, Internet Architecture and Disability, "
                           "95 Ind. L.J. 591, 612 (2020). By and large, the "
                           "literature is surveyed infra notes 40-42."),
        ]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_a_span_with_no_such_note_is_left_alone(self):
        """No antecedent means no inheritance — never fabricate one."""
        refs = [_ref("r1", 5, "See supra notes 900-905 and accompanying text.")]
        self.assertEqual(fn.cross_reference_map(refs), {})


class TestBluebookOutranksTheOtherReaders(unittest.TestCase):
    """Quotation marks mean opposite things in the two styles _note_title serves.

    Chicago encloses the title in them; Bluebook encloses the explanatory
    parenthetical that FOLLOWS the citation.  Reading the quotes first named
    Rose's article "inherently public property" and Frischmann's book
    "infrastructural resources" — the gloss, not the work.
    """

    def setUp(self):
        from core.parse import parsing_common
        self.pc = parsing_common

    def test_the_work_wins_over_the_parenthetical_gloss(self):
        self.assertEqual(
            fn._note_title(
                "See Carol Rose, The Comedy of the Commons: Custom, Commerce, and "
                "Inherently Public Property, 53 U. Chi. L. Rev. 711, 720 (1986) "
                "(describing property held \"inherently public property\").",
                self.pc),
            "The Comedy of the Commons: Custom, Commerce, and Inherently Public Property")

    def test_the_work_wins_over_a_generic_fragment(self):
        self.assertEqual(
            fn._note_title(
                "See Brett M. Frischmann, Infrastructure: The Social Value of "
                "Shared Resources, 89 Tex. L. Rev. 1, 4 (2010).", self.pc),
            "Infrastructure: The Social Value of Shared Resources")

    def test_the_work_wins_over_the_gloss_on_the_dated_path_too(self):
        """The gloss reading is pinned on the reporter-anchored path above; this is
        the same trap on the DATE-anchored one, which is a different reader.

        Read as the title, "infrastructural resources" is not merely wrong — it is
        the title of a section of the very book being cited, so a title search
        returns a real work by the right author in the right year.  Overlap 1.0,
        author and year agreeing, the candidate's own DOI validated: the resolver
        then minted `existence_confidence: high` and called it verified, and eight
        back-references inherited that.  Nothing downstream can catch this; by then
        the fragment is indistinguishable from a genuine short title.
        """
        self.assertEqual(
            fn._note_title(
                "See Brett M. Frischmann, Infrastructure: The Social Value of "
                "Shared Resources, at xiv (2012) (defining “infrastructural "
                "resources” as those that (1) can be “consumed "
                "nonrivalrously” over some appreciable range of demand, (2) are "
                "valued primarily for downstream productive activities, and (3) are "
                "useful as inputs into diverse goods and services).",
                self.pc),
            "Infrastructure: The Social Value of Shared Resources")

    def test_a_chicago_quoted_title_is_still_read(self):
        """No Bluebook anchor, so the quoted reading still applies."""
        self.assertEqual(
            fn._note_title(
                'Julian Arato, "The Perils of Pandemic Exceptionalism" '
                '(Cambridge Univ. Press).', self.pc),
            "The Perils of Pandemic Exceptionalism")


class TestPdfNoteTextNormalisation(unittest.TestCase):
    """The font-aware reader takes glyphs straight off the page, so it bypasses
    `extractors.pdf.postprocess`.  Ligatures and line-break hyphens then survive
    into titles and URLs, which is how one law-review paper carried 39 damaged
    references."""

    def test_ligatures_are_folded(self):
        self.assertEqual(
            fn._normalize_pdf_note_text(
                "https://www.wilsoncenter.org/sites/default/ﬁles/media/x"),
            "https://www.wilsoncenter.org/sites/default/files/media/x")

    def test_a_word_split_across_lines_is_rejoined(self):
        self.assertEqual(
            fn._normalize_pdf_note_text("a trans- boundary harm"),
            "a transboundary harm")
        self.assertEqual(
            fn._normalize_pdf_note_text("Internet Fragmenta- tion: An Overview"),
            "Internet Fragmentation: An Overview")

    def test_a_slug_hyphen_before_a_number_is_left_alone(self):
        """The letter-on-both-sides rule: here the hyphen belongs to the slug."""
        self.assertEqual(
            fn._normalize_pdf_note_text("https://x.com/ford-northern-ontario- 1101895"),
            "https://x.com/ford-northern-ontario- 1101895")


class TestBluebookDatedSourceTitle(unittest.TestCase):
    """Bluebook cites a news story, report or book as "Author, Title, Outlet
    (Date)" — the journal shape with the reporter anchor replaced by a date.
    24 references in one law-review paper reached the resolver with no title
    because only the reporter form was read."""

    def test_outlet_and_date_anchor(self):
        self.assertEqual(
            bb.date_anchored_title(
                "Robert McMillan, China's Great Firewall Spreads Overseas, "
                "Computerworld (Mar. 25, 2010), https://www.computerworld.com/x"),
            "China's Great Firewall Spreads Overseas")

    def test_book_with_a_trailing_pinpoint(self):
        self.assertEqual(
            bb.date_anchored_title(
                "See Noam Lubell, Extraterritorial Use of Force Against "
                "Non-State Actors 193- 95 (2010)."),
            "Extraterritorial Use of Force Against Non-State Actors")

    def test_a_title_ending_in_a_list_is_not_mistaken_for_an_outlet(self):
        """"and Disease" is the tail of the title, not the publication."""
        self.assertEqual(
            bb.date_anchored_title(
                "Daniel E. Lieberman, The Story of the Human Body: Evolution, "
                "Health, and Disease (2013)."),
            "The Story of the Human Body: Evolution, Health, and Disease")

    def test_three_authors_joined_by_ampersand_are_all_consumed(self):
        self.assertEqual(
            bb.date_anchored_title(
                "See generally William J. Drake, Vinton G. Cerf & Wolfgang "
                "Kleinwächter, Internet Fragmenta- tion: An Overview, "
                "World Econ. F. (Jan. 2016)."),
            "Internet Fragmentation: An Overview")

    def test_an_initials_author_list_never_becomes_a_title(self):
        """The guard that matters most: a bare comma list of initials is how
        physics and Vancouver styles write AUTHORS.  Reading its tail as a title
        invented 21 titles out of author names across the corpus."""
        self.assertIsNone(bb.date_anchored_title(
            "S. Yokoyama, R. Ukai, S. C. Armstrong, C. Sornphiphatphong, "
            "T. Kaji, S. Suzuki, J. Yoshikawa, Nat. Photonics (2013)."))
        self.assertIsNone(bb.date_anchored_title(
            "Ahmad MA, Hamid MSA, Yusof A. Effects of low-level and "
            "high-intensity laser therapy (2022)."))

    def test_an_editor_credit_means_the_split_landed_wrong(self):
        self.assertIsNone(bb.date_anchored_title(
            "Henry David Thoreau, Walden, at xiii (Raymond MacDonald Alden ed., "
            "Longmans, Green & Co. 1910)."))

    def test_a_treaty_still_yields_no_title(self):
        self.assertIsNone(bb.date_anchored_title(
            "See Energy Charter Treaty art. 7, Dec. 17, 1994, 2080 U.N.T.S. 95."))

    def test_personal_book_route_requires_a_closed_book_shape(self):
        record = rr.parse_entry(
            "John C. Torpey, The Invention of the Passport 9 (2018).",
            include_generic=False)
        self.assertEqual(record["fields"]["title"]["value"], "The Invention of the Passport")
        self.assertEqual(record["classification"]["source_kind"], "book_like")
        institutional_edition = rr.parse_entry(
            "World Health Organization, Global Report (2d ed. 2018).",
            include_generic=False)
        self.assertEqual(
            institutional_edition["classification"]["source_kind"], "book_like")
        paired = bb.personal_book_route(
            "John Doe & Jane Roe, A Personal Book 9 (2018).")
        self.assertEqual(paired["first_author_surname"], "Doe")

        rejected = (
            "Jane Roe, A Fused Article, 12 Journal of Tests 1 (2018).",
            "Jane Roe, A Book 9 (2018), https://arxiv.org/abs/1234.5678.",
            "Jane Roe, Dated News Story, Daily News (2018).",
            "World Health Organization, Global Report 9 (2018).",
            "Jane Roe, A Book 9 (2018), with John Doe, Another Work 4 (2019).",
        )
        for entry in rejected:
            parsed = rr.parse_entry(entry, include_generic=False)
            self.assertNotEqual(
                ((parsed or {}).get("classification") or {}).get("source_kind"),
                "book_like", entry)


class TestManuscriptPointers(unittest.TestCase):
    """"See supra Section II.B.3.a." names no work.  Resolving it means searching
    for a string that cannot exist: the lookup fails, the note is left looking
    like a source that went missing, and the request still counts against the
    rate limits the real references need."""

    def test_a_bare_section_pointer_is_not_a_source(self):
        refs = [_ref("r1", 355, "See supra Section I.A."),
                _ref("r2", 383, "See supra Sections II.B.2-3.")]
        self.assertEqual(fn.manuscript_pointer_ids(refs), {"r1", "r2"})

    def test_commentary_ending_in_a_section_pointer_is_not_a_source(self):
        refs = [_ref("r1", 8, "These similarities are detailed infra Section III.B.")]
        self.assertEqual(fn.manuscript_pointer_ids(refs), {"r1"})

    def test_a_citation_that_also_points_at_a_section_stays_a_source(self):
        """The guard: a note carrying a citation signature does cite something."""
        refs = [
            _ref("r1", 4, "Final Act of the Congress of Vienna art. 109, June 9, "
                          "1815, 64 Consol. T.S. 454; see supra Section I.A."),
            _ref("r2", 9, "See Morgan Ricks, Networks, Platforms, and Utilities, "
                          "41 Yale J. on Regul. 1 (2024); see also supra Part II."),
        ]
        self.assertEqual(fn.manuscript_pointer_ids(refs), set())

    def test_a_note_pointer_inherits_and_is_not_a_manuscript_pointer(self):
        """"supra note K" has an antecedent; only section pointers have none."""
        refs = [_ref("r1", 1, "Frischmann, The Internet as Infrastructure (2018)."),
                _ref("r2", 2, "Frischmann, supra note 1, at 96.")]
        self.assertEqual(fn.manuscript_pointer_ids(refs), set())


class TestBluebookTitle(unittest.TestCase):
    """Bluebook italicises the article title; italics do not survive PDF text
    extraction, so twelve resolvable articles in one law-review paper carried no
    title at all and the resolver had nothing to search on."""

    def test_title_between_author_block_and_reporter(self):
        self.assertEqual(
            bb.reporter_anchored_title(
                "See David R. Johnson & David Post, Law and Borders—The Rise of "
                "Law in Cyberspace, 48 Stan. L. Rev. 1367, 1392-1401 (1996)."),
            "Law and Borders—The Rise of Law in Cyberspace")

    def test_a_title_containing_commas_is_not_truncated(self):
        """The reason the title is read between two anchors, not between commas."""
        self.assertEqual(
            bb.reporter_anchored_title(
                "Kate Klonick, The New Governors: The People, Rules, and Processes "
                "Governing Online Speech, 131 Harv. L. Rev. 1598, 1603 (2018)."),
            "The New Governors: The People, Rules, and Processes Governing Online Speech")

    def test_a_signal_clause_before_the_author_block_is_skipped(self):
        self.assertEqual(
            bb.reporter_anchored_title(
                "For a clear and concise explanation of how protocol stacking works, "
                "see Christopher S. Yoo, Protocol Layering and Internet Policy, "
                "161 U. Pa. L. Rev. 1707, 1722 (2013)."),
            "Protocol Layering and Internet Policy")

    def test_an_ampersand_reporter_is_not_read_as_a_case_name(self):
        """"Har\\ *v.* J.L." must not trip the "v." case test — it did, and that
        silently rejected three genuine articles."""
        self.assertEqual(
            bb.reporter_anchored_title(
                "See Tejas N. Narechania & Erik Stallman, Internet Federalism, "
                "34 Harv. J.L. & Tech. 547, 559- 65 (2021)."),
            "Internet Federalism")

    def test_a_decided_case_yields_no_title(self):
        self.assertIsNone(bb.reporter_anchored_title(
            "Corfu Channel (U.K. v. Alb.), Judgment, 1949 I.C.J. 4, 28 (Apr. 9)."))

    def test_a_treaty_yields_no_title(self):
        self.assertIsNone(bb.reporter_anchored_title(
            "See Energy Charter Treaty art. 7, Dec. 17, 1994, 2080 U.N.T.S. 95."))

    def test_a_statute_reporter_is_not_a_journal(self):
        self.assertIsNone(bb.reporter_anchored_title(
            "Treaty Between Her Majesty and the United States of America for the "
            "Amicable Settlement of All Causes of Difference, May 8, 1871, 17 Stat. 863."))



class TestFullCitationsAreNotPointers(unittest.TestCase):
    """Second review, G1-G3: a note that cites a work of its own keeps its own
    resolution, even when it starts like "Id"/"Ibid" or mentions "supra note K"."""

    def test_a_full_citation_mentioning_supra_note_k_is_its_own_source(self):
        # G1: the singular "supra note K" was searched anywhere in the entry.
        for raw in (
            "Doe J. A New Theory of Transit Denial. Harvard Law Review. 2020;133:591-612. "
            "See also Lauterpacht, supra note 1, at 331.",
            "Doe, Transit Denied, 108 Geo. L.J. 591, 612 (2020). By and large, the "
            "literature agrees. See Smith, supra note 40.",
            "Doe, Transit Denied, 108 Geo. L.J. 591, 612. See Smith, supra note 40.",
        ):
            self.assertIsNone(fn._classify_cross_reference(raw), raw)
        refs = [_ref("r1", 1, "Lauterpacht E. Freedom of Transit. Grotius Soc. 1958;44:313-356."),
                _ref("r2", 2, "Doe J. A New Theory of Transit Denial. Harvard Law Review. "
                              "2020;133:591-612. See also Lauterpacht, supra note 1, at 331.")]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_a_short_form_supra_still_points_at_note_k(self):
        for raw, expected in (
            ("Lauterpacht, supra note 1, at 331.", ("supra", 1)),
            ("See also Smith, supra note 40.", ("supra", 40)),
            ("Id.; see also Smith, supra note 4.", ("supra", 4)),
            ("See supra notes 291-294 and accompanying text.", ("supra", 291)),
        ):
            self.assertEqual(fn._classify_cross_reference(raw), expected, raw)

    def test_an_author_whose_name_starts_with_ibid_or_id_is_not_ibid(self):
        # G2: "(?:id|ibid)\\.?" had no word boundary.
        for raw in (
            "Ibidunni AS, Ogunnaike OO, Abiodun AJ. Extending the knowledge strategy concept. "
            "Business: Theory and Practice. 2017;18:197-207. doi:10.3846/btp.2017.021",
            "Ibidapo-Obe O, Adesina A. Stochastic modelling of road accidents. "
            "Journal of Applied Sciences. 2003;12:1-10.",
            "Id Software. DOOM. Mesquite, TX: Id Software; 1993.",
            "Ibid Health Ltd. Annual report 2019.",
            "Idris M, Khan A. A study. Journal. 2010;1:1-2.",
            "Ibidunni, A. S. (2017). Extending the knowledge strategy concept. "
            "Business: Theory and Practice, 18, 197-207.",
        ):
            self.assertIsNone(fn._classify_cross_reference(raw), raw)
        refs = [_ref("r1", 1, "Gandhi L. Pembrolizumab plus Chemotherapy. N Engl J Med. 2018;378:2078-92."),
                _ref("r2", 2, "Ibidunni AS, Ogunnaike OO. Extending the knowledge strategy concept. "
                              "Bus Theory Pract. 2017;18:197-207. doi:10.3846/btp.2017.021")]
        self.assertEqual(fn.cross_reference_map(refs), {})

    def test_unpunctuated_ibid_and_id_still_point_back(self):
        for raw in ("Ibid", "Ibid, 271.", "Ibid 271.", "Id at 5.", "Ibid. at 96.",
                    "Id. art. 34(2).", "See also id."):
            self.assertEqual(fn._classify_cross_reference(raw), ("id", None), raw)

    def test_id_followed_by_a_signalled_new_source_is_its_own_source(self):
        # G3: the comment says doubt leaves the note a source of its own.
        for raw in (
            "Id.; see also U.N. Charter art. 2, \u00b6 4.",
            "Id. at 12. See also Restatement (Second) of Contracts \u00a7 90.",
            "Ibid; see also Brownlie, Principles of Public International Law, 7th edn, OUP 2008, 271.",
            "Id. at 14; accord Vienna Convention on the Law of Treaties art. 31, 1155 U.N.T.S. 331.",
        ):
            self.assertIsNone(fn._classify_cross_reference(raw), raw)

    def test_id_with_commentary_or_a_second_pointer_still_points_back(self):
        for raw in ("Id. at 13. The Manual clarifies that the rule is customary.",
                    "Id.; see also id. at 14."):
            self.assertEqual(fn._classify_cross_reference(raw), ("id", None), raw)


class TestSignalsShortFormsAndLocators(unittest.TestCase):
    """Review of G1-G3: the full sources the first fix still swallowed, and the
    genuine pointers it turned into sources."""

    SOURCES = (
        "Id.; see, e.g., U.N. Charter art. 2, \u00b6 4.",
        "ibid; cf Brownlie, Principles of Public International Law, 7th edn, OUP 2008, 271.",
        "Ibid. See further Brownlie, Principles of Public International Law.",
        "Ibid; see also de Vattel, The Law of Nations.",
        "Id.; see also the Restatement (Second) of Contracts \u00a7 90.",
        "Id.; see also 'Transit Denied', The Guardian.",
        "Id. at 12. See also U.N. Charter art. 2, \u00b6 4. But see id. at 15.",
        "Id.; see also REAL ID Act \u00a7 202.",
        "Id.; see also Restatement (Second) of Contracts \u00a7 90, discussed infra Part III.",
        "U.N. Charter art. 2, \u00b6 4; see also Lauterpacht, supra note 1, at 331.",
        "Marbury v. Madison, 5 U.S. (1 Cranch) 137; see also Lauterpacht, supra note 1.",
        "Malcolm Shaw, International Law 45 (8th ed.). But see Lauterpacht, supra note 1.",
        "Lauterpacht, supra note 1, at 331; Jones, The Law of Transit (OUP 2019) 45.",
        "ID.me. Identity verification report.",
    )
    POINTERS = (
        ("Ibidem.", ("id", None)), ("Ibidem, p. 45.", ("id", None)), ("ibidem, 45.", ("id", None)),
        ("Ibid Art 31.", ("id", None)), ("Ibid Chapter 3.", ("id", None)),
        ("Ibid Part III.", ("id", None)), ("IBID P. 12", ("id", None)),
        ("Ibid., p. 12", ("id", None)), ("Id., at 5.", ("id", None)),
        ("Id. at 13. See Part III below.", ("id", None)), ("Id. at 5. See Table 2.", ("id", None)),
        ("Id. at 13. The Manual clarifies that States must see Rule 5 as customary.", ("id", None)),
        ("Id. at 45. The Paris Accord States that transit is free.", ("id", None)),
        ("Id. at 12; see also 14-15.", ("id", None)),
        ("S.C. Res. 1973, supra note 1, \u00b6 4.", ("supra", 1)),
        ("Directive 2004/38, supra note 1, art. 7.", ("supra", 1)),
        ("Civil Rights Act of 1964, supra note 1.", ("supra", 1)),
        ("2016 ICRC Commentary, supra note 1.", ("supra", 1)),
        ("\u201cRussia Blocks Transit,\u201d supra note 1.", ("supra", 1)),
        ("Protocol No. 12 ECHR art. 1, supra note 1.", ("supra", 1)),
        ("Lauterpacht, Freedom of Transit, supra note 1, at 331.", ("supra", 1)),
        ("J. Smith, The Law of Transit Through Many Lands, supra note 1.", ("supra", 1)),
        ("Lauterpacht, supra note 1, at 331. See also Smith, supra note 4.", ("supra", 1)),
    )

    def test_a_signalled_or_listed_source_is_its_own_source(self):
        for raw in self.SOURCES:
            with self.subTest(raw=raw):
                self.assertIsNone(fn._classify_cross_reference(raw))

    def test_genuine_pointers_still_point(self):
        for raw, expected in self.POINTERS:
            with self.subTest(raw=raw):
                self.assertEqual(fn._classify_cross_reference(raw), expected)

if __name__ == "__main__":
    unittest.main()
