#!/usr/bin/env python3
# tests/test_parse_footnote_refs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Chicago Notes-Bibliography: numbered per-page footnotes as references.

Superscript in-text numbers resolve against numbered footnotes at page bottoms,
not against the unnumbered alphabetical end bibliography.  The extractor marks
page boundaries with a form-feed so a footnote can never absorb the next page's
body text, and the detection is strict (a sequential 1,2,3,… run) so ordinary
documents never trigger it.
"""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import patch

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import footnotes as fn
from core.parse import parsing_common as pc
from core.parse import parse_manuscript as pm
from core.parse.parse_manuscript import _consume_footnote_source_metadata


@pytest.mark.parametrize("recovery", ["columns", "links"])
def test_pdf_fallback_preserves_numbered_note_authority(tmp_path, monkeypatch, recovery):
    from core.parse import pdf_links
    from core.parse.extractors import pdf

    notes = {
        1: "Zeta, Z. Final treatment. Journal 1, 1-5 (2011).",
        2: "Gamma, G. Middle treatment. Journal 2, 6-9 (2012).",
        3: "Alpha, A. First treatment. Journal 3, 12-15 (2013).",
    }
    entries = [
        notes[3], "Beta, B. Another treatment. Journal 1, 1-3 (2010).",
        notes[2], "Omega, O. Fourth treatment. Journal 4, 1-7 (2014).", notes[1],
    ]
    end_list = "References\n" + "\n".join(
        f"[{i}] {entry}" for i, entry in enumerate(entries, 1)
    )
    body = "The first claim cites [1]. The second cites [2]. The third cites [3]."
    meta = {"footnote_references": notes}
    if recovery == "links":
        layer = pdf_links.LinkLayer()
        for i, entry in enumerate(entries, 1):
            name = f"ref{i}"
            layer.references[name] = pdf_links.Reference(name, 1, i * 10.0, entry)
        layer.citations.append(pdf_links.Citation(0, (0, 0, 5, 5), "[1]", "ref5"))
        meta["pdf_links"] = layer
    monkeypatch.setattr(pm, "extract_text", lambda *a, **kw: (body, "pdf", meta))
    monkeypatch.setattr(pm.manuscript_identity, "collect_local_evidence", lambda *a: {})
    monkeypatch.setattr(pdf, "_columnaware_bibliography_candidate", lambda *a, **kw:
                        (end_list, False) if recovery == "columns" else None)
    path = tmp_path / "notes.pdf"
    path.write_bytes(b"synthetic extraction fixture")
    parsed, _ = pm.parse(str(path), window=1, citations_mode="numeric")

    refs = {ref["id"]: ref for ref in parsed["references"]}
    assert [(cite["ref_number"], refs[cite["ref_id"]]["raw_entry"])
            for cite in parsed["citations"]] == list(notes.items())
    note_numbers = {row["note_id"]: row["note_number"] for row in parsed["footnote_notes"]}
    assert {row["claim_id"]: note_numbers[row["note_id"]] for row in parsed["claim_footnotes"]} == {
        cite["claim_id"]: cite["ref_number"] for cite in parsed["citations"]
    }


# Inline characterization evidence for the seven canonical normalized notes.
# Article/note identities are regression evidence only, never production selectors.
# "Canonical" means the current _normalize_pdf_note_text output.
CANONICAL_FOOTNOTE_FIXTURES = (
    {
        "paper": "7-135-krishnamurthy",
        "note_number": 86,
        "raw_note": (
            "The rate of tampering ranges from a high of eighty percent for "
            "connections originating in China, owing to the operation of its “Great "
            "Firewall,” to less than ten percent in the United States, United Kingdom, "
            "and Germany; this difference is likely attributable to network-management "
            "techniques deployed by ISPs. Id."
        ),
        "sources": (),
    },
    {
        "paper": "7-135-krishnamurthy",
        "note_number": 197,
        "raw_note": (
            "The missing word in GATT, as we will see below, is “persons.” See infra "
            "Section II.B.3.c."
        ),
        "sources": (),
    },
    {
        "paper": "7-135-krishnamurthy",
        "note_number": 309,
        "raw_note": (
            "The distinction between “horizontal” and “vertical” relations is neatly "
            "explained in Brian Z. Tamanaha, Vertical and Horizontal Dimensions of the "
            "Rule of Law, 73 Emory L.J. 1215, 1217 (2024)."
        ),
        "sources": ((
            85,
            191,
            "Brian Z. Tamanaha, Vertical and Horizontal Dimensions of the Rule of Law, "
            "73 Emory L.J. 1215, 1217 (2024).",
        ),),
    },
    {
        "paper": "7-135-krishnamurthy",
        "note_number": 315,
        "raw_note": (
            "Christopher S. Yoo, Is There a Role for Common Carriage in an "
            "Internet-Based World?, 51 Hou. L. Rev. 545, 556 (2013); see also Teddy "
            "Ray, Off the Rails: Getting Common Carrier Doctrine Back on Its Twin "
            "Tracks, 18 N.Y.U. J.L. & Liberty 1, 6-7 (2024) (detailing a “brief "
            "history” of common-carrier doctrine)."
        ),
        "sources": (
            (
                0,
                116,
                "Christopher S. Yoo, Is There a Role for Common Carriage in an "
                "Internet-Based World?, 51 Hou. L. Rev. 545, 556 (2013)",
            ),
            (
                127,
                248,
                "Teddy Ray, Off the Rails: Getting Common Carrier Doctrine Back on Its "
                "Twin Tracks, 18 N.Y.U. J.L. & Liberty 1, 6-7 (2024)",
            ),
        ),
    },
    {
        "paper": "7-135-krishnamurthy",
        "note_number": 377,
        "raw_note": (
            "Zittrain defines generativity as “a function of a technology’s capacity "
            "for leverage across a range of tasks, adaptability to a range of different "
            "tasks, ease of mastery, and accessibility.” Jonathan L. Zittrain, The "
            "Generative Internet, 119 Harv. L. Rev. 1975, 1981 (2006). He explains that "
            "“[t]he Internet today is exceptionally generative” because “[i]t is "
            "adaptable in the sense that its basic framework for the interconnection of "
            "nodes is amenable to a large number of applications, from e-mail and "
            "instant messaging to telephony and streaming video.” Id. at 1987-88."
        ),
        "sources": ((
            191,
            274,
            "Jonathan L. Zittrain, The Generative Internet, 119 Harv. L. Rev. 1975, "
            "1981 (2006).",
        ),),
    },
    {
        "paper": "7-135-krishnamurthy",
        "note_number": 408,
        "raw_note": (
            "We have some indications that transit will be alive and well in the "
            "twenty-fourth century. On an episode of Star Trek: The Next Generation, we "
            "learn that a treaty between the United Federation of Planets and the "
            "Klingon Empire gives citizens of each polity transit rights in the space "
            "of the other. Yet the crafty crew of the Starship Enterprise invokes the "
            "Treaty’s publichealth provisions to conduct a pretextual “health and "
            "safety” inspection of a Klingon shuttle suspected of trafficking in "
            "stolen Vulcan artifacts (which it was indeed). Star Trek: The Next "
            "Generation: Gambit, Part Two (Paramount television broadcast, aired Mar. "
            "1, 1993). Transit is hardly the only international legal doctrine explored "
            "in the best of the Star Trek series (which is a statement of fact, not of "
            "opinion). See generally Michael P. Scharf & Lawrence D. Roberts, The "
            "Interstellar Relations of the Federation: International Law and “Star "
            "Trek: The Next Generation,” 25 U. Tol. L. Rev. 577 (1994) (examining how "
            "Star Trek: The Next Generation engages with several principles of public "
            "international law)."
        ),
        "sources": (
            (
                542,
                643,
                "Star Trek: The Next Generation: Gambit, Part Two (Paramount television "
                "broadcast, aired Mar. 1, 1993)",
            ),
            (
                808,
                980,
                "Michael P. Scharf & Lawrence D. Roberts, The Interstellar Relations of "
                "the Federation: International Law and “Star Trek: The Next Generation,” "
                "25 U. Tol. L. Rev. 577 (1994)",
            ),
        ),
    },
    {
        "paper": "GroJIL",
        "note_number": 2,
        "raw_note": (
            "Julie Kim, ‘Balancing Regulatory Interests through an Exceptions Framework "
            "under the Right to Regulate Provision in International Investment "
            "Agreements’ (2018) 50(2) The George Washington International Law Review "
            "289;  Jeswald Salacuse, The Law of Investment Treaties (2nd ed. Oxford "
            "University Press, 2015); Kenneth J. Vandevelde, Bilateral Investment "
            "Treaties: History, Policy and Interpretation (2010); and Rudolf Dolzer and "
            "Christopher Schreuer, Principles of International Investment Law (2nd ed. "
            "Oxford: Oxford University Press, 2012)."
        ),
        "sources": (
            (
                0,
                216,
                "Julie Kim, ‘Balancing Regulatory Interests through an Exceptions "
                "Framework under the Right to Regulate Provision in International "
                "Investment Agreements’ (2018) 50(2) The George Washington "
                "International Law Review 289",
            ),
            (
                219,
                307,
                "Jeswald Salacuse, The Law of Investment Treaties (2nd ed. Oxford "
                "University Press, 2015)",
            ),
            (
                309,
                404,
                "Kenneth J. Vandevelde, Bilateral Investment Treaties: History, Policy "
                "and Interpretation (2010)",
            ),
            (
                410,
                540,
                "Rudolf Dolzer and Christopher Schreuer, Principles of International "
                "Investment Law (2nd ed. Oxford: Oxford University Press, 2012)",
            ),
        ),
    },
)


class TestCanonicalFootnoteFixtures(unittest.TestCase):
    def test_fixture_shape_and_exact_source_spans(self):
        self.assertEqual(len(CANONICAL_FOOTNOTE_FIXTURES), 7)
        self.assertEqual(len({(x["paper"], x["note_number"])
                              for x in CANONICAL_FOOTNOTE_FIXTURES}), 7)
        self.assertEqual([len(x["sources"]) for x in CANONICAL_FOOTNOTE_FIXTURES],
                         [0, 0, 1, 2, 1, 2, 4])
        self.assertEqual(sum(len(x["sources"]) for x in CANONICAL_FOOTNOTE_FIXTURES), 10)
        for case in CANONICAL_FOOTNOTE_FIXTURES:
            self.assertTrue(case["raw_note"])
            previous_end = 0
            for start, end, source_text in case["sources"]:
                self.assertGreaterEqual(start, previous_end)
                self.assertGreater(end, start)
                self.assertLessEqual(end, len(case["raw_note"]))
                self.assertEqual(case["raw_note"][start:end], source_text)
                previous_end = end


class TestExtractFootnotes(unittest.TestCase):
    def test_sequential_numbered_prose_with_years_and_counts_is_not_an_apparatus(self):
        pages = (
            "1 Introduction compares measurements from 2018 to 2020 (2020) and "
            "reviews sections 2 and 3.",
            "2 The report considers 12 cases from 2021 and describes three outcomes.",
            "3 The next chapter gives 4 examples from 2022 before its conclusion.",
        )
        self.assertIsNone(fn.extract_footnote_references("\f".join(pages)))
        # Section prose can contain genuine source identifiers without the
        # section numbers being footnote numbers.
        sections = (
            "1 Introduction\n1.1 Background\nWe used doi:10.1234/example-one.",
            "2 Methods\n2.1 Sampling\nThe protocol is at doi:10.1234/example-two.",
            "3 Results\n3.1 Findings\nThe results support our earlier observations.",
        )
        self.assertIsNone(fn.extract_footnote_references("\f".join(sections)))

    def test_numbered_prose_is_not_promoted_by_pdf_parse_references(self):
        from core.parse.extractors.pdf import postprocess

        pages = (
            "1 Introduction compares measurements from 2018 to 2020 (2020) and "
            "reviews sections 2 and 3.",
            "2 The report considers 12 cases from 2021 and describes three outcomes.",
            "3 The next chapter gives 4 examples from 2022 before its conclusion.",
        )
        meta = {}
        processed = postprocess("\f".join(pages), meta)

        self.assertNotIn("\f", processed)
        self.assertNotIn("footnote_references", meta)
        self.assertEqual(pc.default_parse_references("", meta=meta), [])

    def test_explanatory_note_is_retained_inside_a_citation_apparatus(self):
        page1 = "1 Alpha, A. First title. Journal of Things 1, 1-5 (2001)."
        page2 = (
            "2 This explanatory note discusses the method and context without "
            "citing an outside source."
        )
        page3 = "3 Delta, D. Third title. Journal 3, 12-18 (2003)."

        notes = fn.extract_footnote_references("\f".join((page1, page2, page3)))

        self.assertEqual(sorted(notes), [1, 2, 3])
        self.assertIn("without citing an outside source", notes[2])

    def test_sequential_notes_recovered_and_wrapped_lines_joined(self):
        page1 = (
            "Body with a claim.\n80\n\n"
            "1 Alpha, A. & Beta, B. First title here. Journal of Things 1,\n"
            "1-5 (2001).\n"
            "2 Gamma, G. Second title. Journal 2, 6-9 (2002)."
        )
        fourth_notes = (
            ("4 Smith J. Clinical guide (2020), section\n4.1 General principles. doi:10.1234/four",
             "Smith J. Clinical guide (2020), section 4.1 General principles. doi:10.1234/four"),
            ("4 For the detailed analysis, see section\n4.1 of the report.",
             "For the detailed analysis, see section 4.1 of the report."),
        )
        for wrapped, expected in fourth_notes:
            with self.subTest(note=wrapped):
                page2 = (
                    "More body prose here.\n81\n\n"
                    "3 Delta, D. Third title. Journal 3 (2003).\n"
                    f"{wrapped}\n"
                    "5 Epsilon, E. Fifth title. Journal 5 (2005).\n"
                    "6 Zeta, Z. Sixth title. Journal 6 (2006)."
                )
                notes = fn.extract_footnote_references(page1 + "\f" + page2)
                self.assertEqual(notes, {
                    1: "Alpha, A. & Beta, B. First title here. Journal of Things 1, 1-5 (2001).",
                    2: "Gamma, G. Second title. Journal 2, 6-9 (2002).",
                    3: "Delta, D. Third title. Journal 3 (2003).",
                    4: expected,
                    5: "Epsilon, E. Fifth title. Journal 5 (2005).",
                    6: "Zeta, Z. Sixth title. Journal 6 (2006).",
                })

    def test_note_does_not_absorb_next_page_body(self):
        first_note = "Alpha, A. First title. Journal 1 (2001)."
        page2 = ("This is next-page body prose, not a footnote.\n"
                 "2 Beta, B. Second. J 2 (2002).\n3 Gamma, G. Third. J 3 (2003).")
        for section in ("2 Methods section\n2.1 Sampling\nThe body resumes.",
                        "2 Methods (2020), section\n2.1 Sampling. doi:10.1234/methods"):
            with self.subTest(section=section):
                page1 = f"x\n\n1 {first_note}\n{section}"
                notes = fn.extract_footnote_references(page1 + "\f" + page2)
                self.assertEqual(notes[1], first_note)
                self.assertEqual(notes[2], "Beta, B. Second. J 2 (2002).")

    def test_no_formfeed_returns_none(self):
        self.assertIsNone(fn.extract_footnote_references("no page breaks here (2001)."))

    def test_non_sequential_or_too_few_returns_none(self):
        # A couple of stray numbered lines that are not a real apparatus.
        text = "7 Random line one (2001).\f42 Another (2002)."
        self.assertIsNone(fn.extract_footnote_references(text))


class TestBuildNoteReferences(unittest.TestCase):
    def test_structural_publication_year_survives_later_note_commentary_date(self):
        note = (
            "Tim Wu, Network Neutrality, Broadband Discrimination, 2 J. on "
            "Telecomm. & High Tech. L. 141, 150-51 (2013), discussed in a 2018 report."
        )
        ref = fn.build_note_references({901: note})[0]
        self.assertEqual(ref["year"], 2013)
        proof = ref["bibliographic_parse"]["fields"]["year"]
        self.assertEqual(proof["value"], 2013)
        span = proof["spans"][0]
        self.assertEqual(note[span["start"]:span["end"]], "2013")

    def test_ambiguous_structural_year_does_not_fall_back_to_parenthetical_year(self):
        with patch(
            "core.parse.reference_readers.parse_entry",
            return_value={"status": "ambiguous", "fields": {}, "conflicts": []},
        ):
            self.assertIsNone(fn._note_year("Some title (2018)"))

    def test_year_is_last_parenthesised_not_first(self):
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        refs = fn.build_note_references(notes)
        self.assertEqual(refs[0]["year"], 2022)       # not 1900
        self.assertEqual(refs[0]["ref_number"], 1)
        self.assertEqual(refs[0]["provenance"], "footnote")

    def test_quoted_title_preferred(self):
        notes = {1: 'Ziegler, J. et al., "Inflation of the Journal Impact Factor," '
                    'BMJ Health & Care Informatics 32, no. 1 (2025): e101448.'}
        refs = fn.build_note_references(notes)
        self.assertEqual(refs[0]["title"], "Inflation of the Journal Impact Factor")

    def test_apostrophe_in_author_year_journal_citation_does_not_become_title(self):
        text = (
            "Liselotte Odgaard, Home versus abroad: China's foreign policy in the "
            "21st century, 37 Cambridge Rev. Int'l Affs. 60 (2024)"
        )
        self.assertEqual(fn._note_title(text, pc),
                         "Home versus abroad: China's foreign policy in the 21st century")

    def test_bluebook_explanatory_single_quotes_do_not_become_title(self):
        text = (
            "Joseph William Singer, Property and Coercion in Federal Indian Law: The "
            "Conflict Between Critical Theory and Empiricism, 63 S. Cal. L. Rev. 1821, "
            "1824 (1990) (describing 'inherently public property')."
        )
        self.assertEqual(
            fn._note_title(text, pc),
            "Property and Coercion in Federal Indian Law: The Conflict Between "
            "Critical Theory and Empiricism",
        )

    def test_doi_extracted(self):
        notes = {1: "Author, A. A title. Journal (2025). https://doi.org/10.1136/bmjhci-2025-101448."}
        refs = fn.build_note_references(notes)
        self.assertEqual(refs[0]["doi"], "10.1136/bmjhci-2025-101448")

    def test_title_borrowed_from_end_bibliography(self):
        # Abbreviated Nature footnote (no clean title) + the fuller Chicago end
        # bibliography entry for the same source (quoted title) -> enriched.
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        end_bib = (
            'Thelwall, Mike, and Pardeep Sud. "Scopus 1900-2020: Growth in Articles, '
            'Abstracts, Countries, Fields, and Journals." Quantitative Science '
            'Studies 3, no. 1 (2022): 37-50.'
        )
        refs = fn.build_note_references(notes, end_bibliography=end_bib)
        self.assertEqual(refs[0]["title"],
                         "Scopus 1900-2020: Growth in Articles, Abstracts, "
                         "Countries, Fields, and Journals")
        self.assertEqual(refs[0]["title_source"], "end_bibliography")

    def test_title_extension_stays_unresolved_when_end_bibliography_is_ambiguous(self):
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        entry = (
            'Thelwall, Mike, and Pardeep Sud. "Scopus 1900-2020: Growth in Articles, '
            'Abstracts, Countries, Fields, and Journals." Quantitative Science '
            'Studies 3, no. 1 (2022): 37-50.'
        )
        refs = fn.build_note_references(notes, end_bibliography=entry + "\n" + entry)
        self.assertEqual(refs[0]["title"], "Scopus 1900-2020: Growth in articles")
        self.assertNotIn("title_source", refs[0])

    def test_title_extension_does_not_use_other_title_for_same_author_and_year(self):
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        end_bib = (
            'Thelwall, Mike, and Pardeep Sud. "A different article title." '
            'Quantitative Science Studies 3, no. 1 (2022): 37-50.'
        )
        refs = fn.build_note_references(notes, end_bibliography=end_bib)
        self.assertEqual(refs[0]["title"], "Scopus 1900-2020: Growth in articles")
        self.assertNotIn("title_source", refs[0])

    def test_title_extension_requires_matching_complete_page_interval(self):
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        end_bib = (
            'Thelwall, Mike, and Pardeep Sud. "Scopus 1900-2020: Growth in Articles, '
            'Abstracts, Countries, Fields, and Journals." Quantitative Science '
            'Studies 3, no. 1 (2022): 37-51.'
        )
        refs = fn.build_note_references(notes, end_bibliography=end_bib)
        self.assertEqual(refs[0]["title"], "Scopus 1900-2020: Growth in articles")
        self.assertNotIn("title_source", refs[0])

    def test_title_extension_requires_matching_container(self):
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        end_bib = (
            'Thelwall, Mike, and Pardeep Sud. "Scopus 1900-2020: Growth in Articles, '
            'Abstracts, Countries, Fields, and Journals." Different Journal '
            '3, no. 1 (2022): 37-50.'
        )
        refs = fn.build_note_references(notes, end_bibliography=end_bib)
        self.assertEqual(refs[0]["title"], "Scopus 1900-2020: Growth in articles")
        self.assertNotIn("title_source", refs[0])

    def test_unique_matching_extension_entry_supplies_its_own_doi(self):
        notes = {1: "Thelwall, M. & Sud, P. Scopus 1900-2020: Growth in articles. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        wrong = (
            'Thelwall, Mike, and Pardeep Sud. "Scopus 1900-2020: Growth in Articles, '
            'Abstracts, Countries, Fields, and Journals." Quantitative Science '
            'Studies 3, no. 1 (2022): 37-51. https://doi.org/10.1234/wrong.'
        )
        correct = (
            'Thelwall, Mike, and Pardeep Sud. "Scopus 1900-2020: Growth in Articles, '
            'Abstracts, Countries, Fields, and Journals." Quantitative Science '
            'Studies 3, no. 1 (2022): 37-50. https://doi.org/10.1234/correct.'
        )
        refs = fn.build_note_references(notes, end_bibliography=wrong + "\n" + correct)
        self.assertEqual(
            refs[0]["title"],
            "Scopus 1900-2020: Growth in Articles, Abstracts, Countries, Fields, and Journals",
        )
        self.assertEqual(refs[0]["title_source"], "end_bibliography")
        self.assertEqual(refs[0]["doi"], "10.1234/correct")

    def test_complete_footnote_title_is_not_retagged_or_replaced(self):
        full_title = (
            "Scopus 1900-2020: Growth in Articles, Abstracts, Countries, Fields, "
            "and Journals"
        )
        notes = {1: f"Thelwall, M. & Sud, P. {full_title}. "
                    "Quantitative Science Studies 3, 37-50 (2022)."}
        end_bib = (
            f'Thelwall, Mike, and Pardeep Sud. "{full_title}." '
            'Quantitative Science Studies 3, no. 1 (2022): 37-50.'
        )
        refs = fn.build_note_references(notes, end_bibliography=end_bib)
        self.assertEqual(refs[0]["title"], full_title)
        self.assertNotIn("title_source", refs[0])

    def test_no_endbib_match_leaves_title_none(self):
        # A source absent from the end bibliography is not invented a title.
        notes = {1: "Ghost, G. Some untitled note. Venue 1 (2099)."}
        end_bib = 'Other, O. "A Different Paper." Journal 2, no. 1 (2010): 1-2.'
        refs = fn.build_note_references(notes, end_bibliography=end_bib)
        self.assertIsNone(refs[0]["title"])

    def test_author_fragment_title_rejected(self):
        # No quoted title and only an author-block fragment survives -> None,
        # rather than a misleading "& Sud, P." title.
        title = fn._note_title("Sud, P. & Ng, K.", __import__(
            "core.parse.parsing_common", fromlist=["x"]))
        self.assertIsNone(title)

    def test_complete_institutional_web_note_keeps_literal_title(self):
        raw = (
            "Appendix: International Law in Cyberspace, Gov’t Neth. 1-2 "
            "(Sep. 26, 2019), "
            "https://database.cyberpolicyportal.org/entity/dykx1kik2r?"
            "file=1659691180465kl1jzsk0a7.pdf "
            "[https://perma.cc/ABCD-1234]."
        )
        ref = fn.build_note_references({109: raw})[0]
        self.assertEqual(ref["title"], "Appendix: International Law in Cyberspace")
        self.assertEqual(ref["year"], 2019)
        self.assertEqual(
            ref["url"],
            "https://database.cyberpolicyportal.org/entity/dykx1kik2r?"
            "file=1659691180465kl1jzsk0a7.pdf",
        )

    def test_institutional_note_title_requires_all_structural_anchors(self):
        raw = (
            "Appendix: International Law in Cyberspace, Gov’t Neth. 1-2 "
            "(Sep. 26, 2019), "
            "https://database.cyberpolicyportal.org/entity/dykx1kik2r?"
            "file=1659691180465kl1jzsk0a7.pdf"
        )
        incomplete = (
            raw.replace("Appendix: International Law in Cyberspace", "Appendix International Law in Cyberspace"),
            raw.replace("Gov’t Neth.", "Government Netherlands"),
            raw.replace("1-2 ", ""),
            raw.replace("Sep. 26, 2019", "2019"),
            raw.rsplit(", https://", 1)[0],
        )
        for text in incomplete:
            with self.subTest(text=text):
                self.assertIsNone(fn._note_title(text, pc))


class TestSingleEmbeddedLegalSourceSpan(unittest.TestCase):
    NOTE_78 = (
        "For a clear and concise explanation of how protocol stacking works, "
        "see Christopher S. Yoo, Protocol Layering and Internet Policy, "
        "161 U. Pa. L. Rev. 1707, 1722 (2013)."
    )

    def test_supported_embedded_single_sources(self):
        cases = (
            (self.NOTE_78, (72, 168)),
            (next(x["raw_note"] for x in CANONICAL_FOOTNOTE_FIXTURES if x["note_number"] == 309), (85, 191)),
            (next(x["raw_note"] for x in CANONICAL_FOOTNOTE_FIXTURES if x["note_number"] == 377), (191, 274)),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(fn._single_embedded_legal_source_span(text), expected)

    def test_unsupported_or_non_embedded_notes_return_none(self):
        cases = (
            *(x["raw_note"] for x in CANONICAL_FOOTNOTE_FIXTURES if x["note_number"] in (86, 197, 315, 408)),
            next(x["raw_note"] for x in CANONICAL_FOOTNOTE_FIXTURES if x["paper"] == "GroJIL"),
            self.NOTE_78[72:168],
            "See Christopher S. Yoo, Protocol Layering and Internet Policy, 161 U. Pa. L. Rev. 1707, 1722 (2013).",
            "Explanatory prose cites Yoo (2013) without a legal reporter.",
            self.NOTE_78 + " See Brian Z. Tamanaha, Vertical Dimensions of Rule of Law, 73 Emory L. Rev. 1215, 1217 (2024).",
            self.NOTE_78[:-1],
            self.NOTE_78.replace("(2013).", "(2013"),
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertIsNone(fn._single_embedded_legal_source_span(text))

    def test_build_note_references_extracts_source_and_keeps_private_provenance(self):
        refs = fn.build_note_references({78: self.NOTE_78})
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["raw_entry"], self.NOTE_78[72:168])
        self.assertEqual(refs[0]["_footnote_source"], {
            "note_number": 78, "raw_note": self.NOTE_78,
            "raw_start": 72, "raw_end": 168,
            "extraction_status": "sources_extracted", "source_order": 0,
        })

    def test_build_note_references_preserves_nonmatching_note_as_whole_source(self):
        raw_note = "See generally the discussion of protocol layers (2013)."
        ref = fn.build_note_references({79: raw_note})[0]
        self.assertEqual(ref["raw_entry"], raw_note)
        self.assertEqual(ref["_footnote_source"], {
            "note_number": 79, "raw_note": raw_note,
            "raw_start": 0, "raw_end": len(raw_note),
            "extraction_status": "sources_extracted", "source_order": 0,
        })

    def test_embedded_sources_ignore_leading_prose_and_quoted_treaty_text(self):
        legal = (
            "Admittedly, that conclusion is contested by Brett M. Frischmann, "
            "The Internet as Infrastructure, 39 Cardozo L. Rev. 1621, 1625 (2018)."
        )
        article = (
            "On carve-out from investor-state arbitration see Sparsha Janardhan, "
            "'Harnessing Trade and Investment Agreements to Promote Public Health' "
            "(2021) 40 Drug and Alcohol Review 41, 44-45. ."
        )
        for note, author in ((legal, "Brett M. Frischmann"),
                             (article, "Sparsha Janardhan")):
            with self.subTest(author=author):
                ref = fn.build_note_references({393: note})[0]
                self.assertTrue(ref["raw_entry"].startswith(author))
                self.assertNotIn(note[:20], ref["raw_entry"])
        article_ref = fn.build_note_references({32: article})[0]
        self.assertEqual(
            article_ref["title"],
            "Harnessing Trade and Investment Agreements to Promote Public Health",
        )

    def test_real_governance_seams_shape_isolated_from_leading_commentary(self):
        note = (
            "Admittedly, there are many seams in this network, each of which offers "
            "governance opportunities. See Brett Frischmann & Paul Ohm, Governance "
            "Seams, 37 Harv. J.L. & Tech. 1117, 1119 (2023)."
        )
        ref = fn.build_note_references({393: note})[0]
        self.assertTrue(ref["raw_entry"].startswith("Brett Frischmann & Paul Ohm"))
        self.assertEqual(ref["title"], "Governance Seams")

    def test_real_leading_prose_compare_projects_two_web_sources(self):
        note = (
            "The analogy is useful for the infrastructure. Compare Julian Sanchez, "
            "The Tubes Are Full of Ted Stevens!, Reason (July 14, 2006), "
            "https://reason.com/tubes [https://perma.cc/D8TE-HDFR], with Tim Sohn, "
            "Trevor Paglen Plumbs the Internet, New Yorker (Sep. 22, 2015), "
            "https://newyorker.com/paglen [https://perma.cc/L45T-CBMB]."
        )
        parent, first, second = fn.build_note_references({25: note})
        self.assertEqual(parent["_footnote_projection"]["source_count"], 2)
        self.assertTrue(first["raw_entry"].startswith("Julian Sanchez"))
        self.assertTrue(second["raw_entry"].startswith("Tim Sohn"))

    def test_semicolon_bibliographies_project_only_proven_source_clauses(self):
        cases = (
            next(x for x in CANONICAL_FOOTNOTE_FIXTURES if x["note_number"] == 315),
            next(x for x in CANONICAL_FOOTNOTE_FIXTURES if x["paper"] == "GroJIL"),
        )
        for case in cases:
            with self.subTest(note=case["note_number"]):
                refs = fn.build_note_references({case["note_number"]: case["raw_note"]})
                parent, *children = refs
                self.assertEqual(parent["_footnote_projection"]["source_count"],
                                 len(case["sources"]))
                self.assertEqual([child["raw_entry"] for child in children],
                                 [source[2] for source in case["sources"]])
                self.assertEqual(
                    [(child["_footnote_projection"]["raw_start"],
                      child["_footnote_projection"]["raw_end"])
                     for child in children],
                    [(source[0], source[1]) for source in case["sources"]],
                )

    def test_real_three_source_bluebook_list_is_projected(self):
        note = (
            "See, e.g., Tim Wu, Network Neutrality, Broadband Discrimination, 2 J. "
            "on Telecomm. & High Tech. L. 141, 150-51 (2003); Christopher S. Yoo, "
            "Beyond Network Neutrality, 19 Harv. J.L. & Tech. 1, 4 (2005); Susan P. "
            "Crawford, Network Rules, 70 Law & Contemp. Probs. 51, 52 (2007)."
        )
        parent, *children = fn.build_note_references({312: note})
        self.assertEqual(parent["_footnote_projection"]["source_count"], 3)
        expected_entries = (
            "Tim Wu, Network Neutrality, Broadband Discrimination, 2 J. on "
            "Telecomm. & High Tech. L. 141, 150-51 (2003)",
            "Christopher S. Yoo, Beyond Network Neutrality, 19 Harv. J.L. & Tech. "
            "1, 4 (2005)",
            "Susan P. Crawford, Network Rules, 70 Law & Contemp. Probs. 51, 52 (2007)",
        )
        self.assertEqual([child["raw_entry"] for child in children], list(expected_entries))
        self.assertEqual([child["title"] for child in children], [
            None, "Beyond Network Neutrality", "Network Rules",
        ])
        self.assertEqual([child["_footnote_projection"]["note_number"]
                          for child in children], [312, 312, 312])
        self.assertEqual([child["_footnote_projection"]["source_order"]
                          for child in children], [0, 1, 2])
        self.assertEqual([child["_footnote_projection"]["source_count"]
                          for child in children], [3, 3, 3])
        self.assertEqual(
            [(child["_footnote_projection"]["raw_start"],
              child["_footnote_projection"]["raw_end"])
             for child in children],
            [(note.index(entry), note.index(entry) + len(entry))
             for entry in expected_entries],
        )
        self.assertEqual(parent["_footnote_projection"]["raw_note"], note)

    def test_compound_book_children_keep_work_titles_not_publishers(self):
        note = (
            "Julie Kim, ‘Balancing Regulatory Interests through an Exceptions Framework’ "
            "(2018) 50 The George Washington International Law Review 289; Jeswald "
            "Salacuse, The Law of Investment Treaties (2nd ed. Oxford University Press, "
            "2015); Kenneth J. Vandevelde, Bilateral Investment Treaties: History, Policy "
            "and Interpretation (2010); and Rudolf Dolzer and Christopher Schreuer, "
            "Principles of International Investment Law (2nd ed. Oxford: Oxford University "
            "Press, 2012)."
        )
        _, *children = fn.build_note_references({2: note})
        self.assertEqual([child["title"] for child in children], [
            "Balancing Regulatory Interests through an Exceptions Framework",
            "The Law of Investment Treaties",
            "Bilateral Investment Treaties: History, Policy and Interpretation",
            "Principles of International Investment Law",
        ])

    def test_semicolon_in_commentary_remains_a_single_source(self):
        note = (
            "The panel considered the treaty in 2020; however, the record gives "
            "no independent bibliography."
        )
        refs = fn.build_note_references({312: note})
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["raw_entry"], note)
        self.assertIn("_footnote_source", refs[0])

    def test_leading_compare_projects_two_isolated_sources(self):
        raw = (
            "Compare Alice Author, First Article About Networks, 12 Yale L.J. 34 (2020), "
            "with Bob Writer, Second Article About Rules, 13 Duke L.J. 56 (2021)."
        )
        parent, first, second = fn.build_note_references({94: raw})
        self.assertEqual(parent["ref_number"], 94)
        self.assertEqual((first["ref_number"], second["ref_number"]), (95, 96))
        self.assertEqual(first["raw_entry"], raw[8:74])
        self.assertEqual(second["raw_entry"], raw[81:])
        self.assertNotIn("Bob Writer", first["raw_entry"])
        self.assertEqual(first["title"], "First Article About Networks")
        self.assertEqual(second["title"], "Second Article About Rules")
        self.assertEqual(first["_footnote_projection"]["parent_ref_id"], parent["id"])
        self.assertEqual(second["_footnote_projection"]["source_order"], 1)

    def test_v15_compare_note_has_two_exact_source_spans(self):
        raw = (
            "Compare Anupam Chander & Paul M. Schwartz, Privacy and/or Trade, 90 U. Chi. L. Rev. "
            "49, 52-53 (2023) (arguing in favor of harmonizing data privacy and trade law), with "
            "Kristina Irion, Margot E. Kaminski & Svetlana Yakovleva, Privacy Peg, Trade Hole: Why "
            "We (Still) Shouldn’t Put Data Privacy in Trade Law, U. Chi. L. Rev. Online (Mar. 27, "
            "2023), https://lawreviewblog.uchicago.edu/2023/03/27/irion-kaminski-yakovleva "
            "[https://perma.cc/S2BM-3U4C] (arguing that we should exempt rules around data privacy "
            "from trade law)."
        )
        _, first, second = fn.build_note_references({94: raw})
        connector = raw.index(", with ")
        self.assertEqual(first["raw_entry"], raw[len("Compare "):connector])
        self.assertEqual(second["raw_entry"], raw[connector + len(", with "):])
        self.assertNotIn("https://lawreviewblog", first["raw_entry"])
        self.assertIn("https://lawreviewblog", second["raw_entry"])

    def test_incomplete_or_multiple_leading_compare_is_ambiguous(self):
        for raw in (
            "Compare Alice Author, First Article, 12 Yale L.J. 34 (2020), with prose only.",
            "Compare Alice Author, First Article, 12 Yale L.J. 34 (2020), with "
            "Bob Writer, Second Article, 13 Duke L.J. 56 (2021), with more prose.",
        ):
            with self.subTest(raw=raw):
                refs = fn.build_note_references({94: raw})
                self.assertEqual(len(refs), 1)
                self.assertEqual(refs[0]["_footnote_projection"]["extraction_status"], "ambiguous")

    def test_compare_words_outside_the_closed_grammar_remain_one_source(self):
        for raw in (
            "See Alice Author, First Article with a Comparative Title, 12 Yale L.J. 34 (2020).",
            "Alice Author, First Article (with appendix), 12 Yale L.J. 34 (2020).",
        ):
            with self.subTest(raw=raw):
                refs = fn.build_note_references({94: raw})
                self.assertEqual(len(refs), 1)
                self.assertIn("_footnote_source", refs[0])

    def test_compare_in_an_ordinary_title_remains_whole_note_source(self):
        raw = "John Smith, A Framework to Compare Legal Systems, 12 Harv. L. Rev. 34 (2020)."
        self.assertEqual(fn._compare_note_source_spans(raw), ("not_comparative", None))
        refs = fn.build_note_references({94: raw})
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["raw_entry"], raw)
        self.assertIn("_footnote_source", refs[0])

    def test_compare_children_do_not_reduce_note_level_coverage(self):
        raw = (
            "Compare Alice Author, First Article About Networks, 12 Yale L.J. 34 (2020), "
            "with Bob Writer, Second Article About Rules, 13 Duke L.J. 56 (2021)."
        )
        refs = fn.build_note_references({94: raw})
        citations = [{"claim_id": "claim-1", "ref_id": refs[0]["id"]}]
        _, sources, _, parents = _consume_footnote_source_metadata(refs, citations, "ms-1")
        coverage = pm._reference_coverage(
            pm._coverage_references(refs, sources, parents), citations, "glyphs"
        )
        self.assertEqual((coverage["cited"], coverage["total"], coverage["uncited"]), (1, 1, []))

    def test_parse_payload_projection_removes_private_metadata(self):
        refs = fn.build_note_references({78: self.NOTE_78})
        citations = [
            {"claim_id": "claim-1", "ref_id": refs[0]["id"]},
            {"claim_id": "claim-1", "ref_id": refs[0]["id"]},
        ]
        notes, sources, claim_footnotes, parents = _consume_footnote_source_metadata(
            refs, citations, "ms-fixed"
        )
        self.assertNotIn("_footnote_source", refs[0])
        self.assertEqual(notes[0]["manuscript_id"], "ms-fixed")
        self.assertEqual(notes[0]["raw_note"], self.NOTE_78)
        self.assertEqual(sources[0]["ref_id"], refs[0]["id"])
        self.assertEqual(
            claim_footnotes,
            [{"claim_id": "claim-1", "note_id": notes[0]["note_id"]}],
        )
        self.assertEqual(parents, [{"note_id": notes[0]["note_id"], "ref_id": refs[0]["id"]}])

    def test_document_gate_controls_footnote_projection(self):
        with patch.object(fn, "build_note_references", wraps=fn.build_note_references) as build:
            pc.default_parse_references("", meta={})
            build.assert_not_called()
            refs = pc.default_parse_references(
                "", meta={"footnote_references": {78: self.NOTE_78}}
            )
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["raw_entry"], self.NOTE_78[72:168])


if __name__ == "__main__":
    unittest.main()
