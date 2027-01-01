# tests/test_oa_document_identity.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused cases for layout-split PDF identity confirmation."""

from core.resolve import sources


_CASES = {
    "attention_ref37": {
        "ref": {
            "title": "Attention Is All You Need",
            "raw_entry": ("Vaswani A, et al. Attention Is All You Need. In Advances in "
                          "Neural Information Processing Systems. 2017."),
            "ay_surname": "vaswani", "year": 2017,
        },
        "context": {"title": "Attention Is All You Need", "year": 2017,
                    "canonical_host": True},
        "text": ("Attention Is\nlarge layout affiliation block with repeated institution "
                 "department correspondence and publication navigation text placed between "
                 "title columns\nAll You Need\nAshish Vaswani, Noam Shazeer, Niki Parmar\n"
                 "Neural Information Processing Systems 2017\nAbstract\nReadable paper body."),
    },
    "bert_ref32": {
        "ref": {
            "title": "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
            "raw_entry": ("Devlin J, Chang MW, Lee K, Toutanova K. BERT: Pre-training of Deep "
                          "Bidirectional Transformers for Language Understanding. In Proceedings "
                          "of NAACL. 2019."),
            "ay_surname": "devlin", "year": 2019,
        },
        "context": {
            "title": "BERT Pre-training of Deep Bidirectional Transformers for Language Understanding",
            "year": 2019, "canonical_host": True,
        },
        "text": ("BERT: Pre-training of Deep\nconference header affiliation copyright "
                 "correspondence publication navigation institutional layout text placed between "
                 "title columns with multiple department laboratory university address contact "
                 "author funding manuscript track session paper submission revision camera ready "
                 "proceedings archive page navigation footer and publisher rights markers\n"
                 "Bidirectional Transformers for Language Understanding\nJacob Devlin, Ming-Wei "
                 "Chang, Kenton Lee, Kristina Toutanova\nProceedings of NAACL 2019\nAbstract\n"
                 "Readable paper body."),
    },
    "bert_bibliography_only": {
        "ref": {
            "title": "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
            "raw_entry": ("Devlin J, et al. BERT: Pre-training of Deep Bidirectional Transformers "
                          "for Language Understanding. NAACL. 2019."),
            "year": 2019,
        },
        "context": {
            "title": "BERT Pre-training of Deep Bidirectional Transformers for Language Understanding",
            "year": 2019, "canonical_host": True,
        },
        "text": ("A different article by Brown.\nAbstract\nThis is an unrelated study.\n"
                 "References\nDevlin J. BERT: Pre-training of Deep Bidirectional Transformers "
                 "for Language Understanding. NAACL. 2019."),
    },
    "consort_ref14_bibliography_only": {
        "ref": {
            "title": ("CONSORT 2010 Explanation and Elaboration: updated guidelines for reporting "
                      "parallel group randomised trials"),
            "raw_entry": ("Moher D, et al. CONSORT 2010 Explanation and Elaboration: updated "
                          "guidelines for reporting parallel group randomised trials. BMJ. 2010."),
            "year": 2010,
        },
        "context": {
            "title": ("CONSORT 2010 Explanation and Elaboration: updated guidelines for reporting "
                      "parallel group randomised trials"),
            "year": 2010, "canonical_host": True,
        },
        "text": ("A different clinical article by Green.\nAbstract\nUnrelated trial reporting "
                 "content.\nBibliography\nMoher D. CONSORT 2010 Explanation and Elaboration: "
                 "updated guidelines for reporting parallel group randomised trials. BMJ. 2010."),
    },
}

_ICMJE_INDEX = (
    "Table of Contents\n"
    "b. Abstract\n"
    "e. Results\n"
    "f. Discussion\n"
    "g. References\n"
    "i. General Considerations\n"
    "ii. Style and Format\n"
    "h. Tables\n"
)
_ICMJE_TITLE = (
    "Journal Recommendations for the Conduct, Reporting, Editing, and Publication "
    "of Scholarly Work"
)
_ICMJE_CLINICAL_TITLE = "Clinical Guidance for Reporting Scholarly Work"
_ICMJE_CLINICAL_INDEX = (
    "Table of Contents\n"
    "b. Abstract\n"
    "e. Results\n"
    "f. Discussion\n"
    "g. References\n"
    "i. General Considerations\n"
    f"ii. {_ICMJE_CLINICAL_TITLE}\n"
    "h. Tables\n"
)


def _icmje_ref() -> dict:
    return {
        "title": _ICMJE_TITLE,
        "raw_entry": f"ICMJE. {_ICMJE_TITLE}. 2024.",
        "year": 2024,
    }


def _icmje_clinical_ref() -> dict:
    return {
        "title": _ICMJE_CLINICAL_TITLE,
        "raw_entry": f"Smith. {_ICMJE_CLINICAL_TITLE}. 2024.",
        "year": 2024,
    }


def _case(name: str) -> dict:
    return _CASES[name]


def test_attention_ref37_layout_split_title_is_confirmed_with_front_page_context():
    case = _case("attention_ref37")
    probe = sources.document_identity_probe(case["ref"], case["text"], candidate_context=case["context"])
    assert probe["ok"] is True
    assert probe["reason_code"] == "identity_confirmed_layout_split_front_matter"
    assert "canonical_host" in probe["layout_split_context_signals"]


def test_ligature_in_extracted_title_is_confirmed_only_from_front_matter():
    ref = {
        "title": "Efficient Classification",
        "raw_entry": "Smith J. Efficient Classification. 2020.",
        "ay_surname": "smith",
        "year": 2020,
    }
    text = "Efficient Classiﬁcation\nJane Smith\nAbstract\nPaper body."

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is True


def test_ligature_in_bibliography_does_not_confirm_identity():
    ref = {
        "title": "Efficient Classification",
        "raw_entry": "Smith J. Efficient Classification. 2020.",
        "ay_surname": "smith",
        "year": 2020,
    }
    text = "Other article\nAbstract\nBody.\nReferences\nSmith J. Efficient Classiﬁcation. 2020."

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is False
    assert probe["reason_code"] == "expected_title_only_in_bibliography"


def test_bert_ref32_layout_split_title_is_confirmed_with_front_page_context():
    case = _case("bert_ref32")
    probe = sources.document_identity_probe(case["ref"], case["text"], candidate_context=case["context"])
    assert probe["ok"] is True
    assert probe["reason_code"] == "identity_confirmed_layout_split_front_matter"


def test_dispersed_gpt_title_tokens_are_not_confirmed_by_resolver_context():
    ref = {
        "title": "Improving language understanding with unsupervised learning",
        "raw_entry": (
            "Radford A, et al. Improving language understanding with unsupervised "
            "learning. OpenAI. 2018."
        ),
        "ay_surname": "radford",
        "year": 2018,
    }
    text = (
        "Improving Language Understanding by Generative Pre-Training\n"
        "Alec Radford\n"
        + "x " * 700
        + "with unsupervised learning\nAbstract\nPaper body."
    )
    context = {
        "title": "Improving language understanding with unsupervised learning",
        "year": 2018,
        "canonical_host": True,
    }

    probe = sources.document_identity_probe(ref, text, candidate_context=context)

    assert probe["ok"] is False
    assert probe["decision"] == "inconclusive"
    assert probe["reason_code"] == "title_tokens_dispersed"
    assert probe["title_span_ratio"] > 100


def test_layout_split_does_not_treat_candidate_context_as_independent_signal():
    ref = {
        "title": "Compact multiline title",
        "raw_entry": "Smith A. Compact multiline title.",
        "ay_surname": "smith",
    }
    text = "Compact " + "x " * 30 + "multiline title\nAlice Smith\nAbstract\nBody."
    context = {"title": "Compact multiline title", "canonical_host": True}

    probe = sources.document_identity_probe(ref, text, candidate_context=context)

    assert probe["ok"] is False
    assert probe["decision"] == "inconclusive"
    assert probe["reason_code"] == "title_tokens_dispersed"


def test_layout_split_front_matter_wins_over_exact_title_repeated_in_bibliography():
    case = _case("attention_ref37")
    text = case["text"] + (
        "\nReferences\nVaswani A, et al. Attention Is All You Need. "
        "Advances in Neural Information Processing Systems. 2017."
    )
    probe = sources.document_identity_probe(
        case["ref"], text, candidate_context=case["context"]
    )
    assert probe["ok"] is True
    assert probe["decision"] == "confirmed"
    assert probe["reason_code"] == "identity_confirmed_layout_split_front_matter"


def test_candidate_venue_prefix_keeps_exact_parsed_title_for_attention_ref37():
    ref = {
        "title": "Grammar as a foreign language",
        "raw_entry": (
            "Vinyals O, Kaiser L, Koo T, Petrov S, Sutskever I, Hinton G. "
            "Grammar as a foreign language. In Advances in Neural Information "
            "Processing Systems. 2015."
        ),
        "ay_surname": "vinyals",
        "year": 2015,
    }
    context = {
        "title": "NIPS - Grammar as a foreign language",
        "year": 2015,
        "canonical_host": True,
    }
    head_text = (
        "Grammar as a Foreign Language\n"
        "Oriol Vinyals, Lukasz Kaiser, Terry Koo, Slav Petrov, Ilya Sutskever, "
        "Geoffrey Hinton\n"
        "Advances in Neural Information Processing Systems 2015\n"
        "Abstract\nWe propose a method for learning natural language grammar."
    )
    probe = sources.document_identity_probe(ref, head_text, candidate_context=context)
    assert probe["ok"] is True
    assert probe["expected_title_source"] == "citation"
    assert probe["title_overlap"] == 1.0
    assert probe["title_ordered_ratio"] == 1.0


def test_candidate_venue_prefix_does_not_rescue_bibliography_only_title():
    ref = {
        "title": "Grammar as a foreign language",
        "raw_entry": "Vinyals O, et al. Grammar as a foreign language. NIPS. 2015.",
        "ay_surname": "vinyals",
        "year": 2015,
    }
    context = {
        "title": "NIPS - Grammar as a foreign language",
        "year": 2015,
        "canonical_host": True,
    }
    text = (
        "A different paper by Brown.\nAbstract\nUnrelated methods and results.\n"
        "References\nVinyals O. Grammar as a foreign language. NIPS. 2015."
    )
    probe = sources.document_identity_probe(ref, text, candidate_context=context)
    assert probe["ok"] is False
    assert probe["decision"] == "rejected"
    assert probe["reason_code"] == "expected_title_only_in_bibliography"


def test_bert_title_only_in_bibliography_is_still_rejected_despite_candidate_context():
    case = _case("bert_bibliography_only")
    probe = sources.document_identity_probe(case["ref"], case["text"], candidate_context=case["context"])
    assert probe["ok"] is False
    assert probe["decision"] == "rejected"
    assert probe["reason_code"] == "expected_title_only_in_bibliography"


def test_consort_ref14_title_only_in_bibliography_is_still_rejected():
    case = _case("consort_ref14_bibliography_only")
    probe = sources.document_identity_probe(case["ref"], case["text"], candidate_context=case["context"])
    assert probe["ok"] is False
    assert probe["decision"] == "rejected"
    assert probe["reason_code"] == "expected_title_only_in_bibliography"


def test_icmje_table_of_contents_sections_do_not_hide_article_title_in_body():
    ref = _icmje_ref()
    text = (
        _ICMJE_INDEX
        + f"\n{_ICMJE_TITLE}\nInternational Committee of Medical Journal Editors\n"
        "Abstract\nGuidance for authors and editors."
    )

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is True


def test_icmje_rejects_bibliography_after_section_headings_without_contents_signal():
    ref = _icmje_clinical_ref()
    text = (
        "Unrelated article\nAbstract\nStudy text.\n"
        "e. Results\nf. Discussion\ng. References\n"
        "i. Smith, Clinical Guidance for Reporting Scholarly Work, 2024\n"
        "h. Tables"
    )

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is False
    assert probe["reason_code"] == "expected_title_only_in_bibliography"


def test_icmje_title_only_in_index_is_not_document_identity():
    ref = _icmje_clinical_ref()
    index_variants = (
        _ICMJE_CLINICAL_INDEX,
        _ICMJE_CLINICAL_INDEX.replace(
            f"ii. {_ICMJE_CLINICAL_TITLE}\n",
            f"ii.\n{_ICMJE_CLINICAL_TITLE}\n",
        ),
    )
    for index in index_variants:
        text = index + "Unrelated article\nAbstract\nStudy text."

        probe = sources.document_identity_probe(ref, text)

        assert probe["ok"] is False


def test_icmje_title_only_in_index_and_real_bibliography_is_not_document_identity():
    ref = _icmje_clinical_ref()
    text = (
        _ICMJE_CLINICAL_INDEX
        + "Unrelated article\nAbstract\nStudy text.\n"
        + f"References\nSmith J. {_ICMJE_CLINICAL_TITLE}. 2024."
    )

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is False


def test_icmje_index_title_also_in_article_body_confirms_identity():
    ref = _icmje_clinical_ref()
    text = (
        _ICMJE_CLINICAL_INDEX
        + f"\n{_ICMJE_CLINICAL_TITLE}\nSmith et al.\nAbstract\nStudy text."
    )

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is True


def test_icmje_without_contents_heading_confirms_title_before_real_sections():
    ref = _icmje_ref()
    text = (
        _ICMJE_INDEX.removeprefix("Table of Contents\n")
        + f"\n{_ICMJE_TITLE}\nInternational Committee of Medical Journal Editors\n"
        "Abstract\nGuidance for authors and editors.\n"
        "e. Results\nThe recommendations describe reporting results.\n"
        "f. Discussion\nThe discussion covers editorial responsibilities.\n"
        "g. References\nSmith J. Clinical Guidance for Reporting Scholarly Work. 2024."
    )

    probe = sources.document_identity_probe(ref, text)

    assert probe["ok"] is True


def test_icmje_title_after_index_is_rejected_when_only_in_real_references():
    ref = _icmje_ref()
    for heading in ("1. References", "g. References"):
        text = (
            _ICMJE_INDEX
            + "A different article by Brown.\nAbstract\nUnrelated guidance.\n"
            + f"{heading}\nSmith J. {_ICMJE_TITLE}. 2024."
        )

        probe = sources.document_identity_probe(ref, text)

        assert probe["ok"] is False
        assert probe["reason_code"] == "expected_title_only_in_bibliography"


def test_consort_layout_split_accepts_canonical_resolved_function_word_variant():
    ref = {
        "title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by PubMed"
        ),
        "raw_entry": (
            "Hopewell S, et al. The quality of reports of randomised trials in 2000 and "
            "2006: a comparative study of articles indexed by PubMed. BMJ. 2010."
        ),
        "ay_surname": "hopewell",
        "year": 2010,
    }
    text = (
        "The quality of reports of randomised trials in 2000 and 2006: comparative "
        "study of articles indexed in PubMed\nSally Hopewell et al.\nBMJ 2010\n"
        "Abstract\nReadable paper body."
    )
    resolved = {
        "matched_title": (
            "The quality of reports of randomised trials in 2000 and 2006: comparative "
            "study of articles indexed in PubMed"
        )
    }
    context = {
        "title": resolved["matched_title"],
        "year": 2010,
        "canonical_host": True,
        "identifiers": {"doi": "10.1136/bmj.c723", "pmcid": "PMC2844941", "pmid": "20332510"},
    }

    probe = sources.document_identity_probe(ref, text, resolved, context)

    assert probe["ok"] is True
    assert probe["reason_code"] == "identity_confirmed_layout_split_front_matter"
    assert probe["title_ordered_ratio"] == 1.0
    assert probe["expected_title_source"] == "citation_resolved_function_word_variant"


def test_consort_layout_split_rejects_missing_preposition():
    ref = {
        "title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by PubMed"
        ),
        "raw_entry": "Hopewell S, et al. The quality of reports of randomised trials. BMJ. 2010.",
        "ay_surname": "hopewell",
        "year": 2010,
    }
    text = (
        "The quality of reports randomised trials in 2000 and 2006: a comparative study "
        "of articles indexed by PubMed\nSally Hopewell et al.\nBMJ 2010\n"
        "Abstract\nReadable paper body."
    )
    context = {"title": ref["title"], "year": 2010, "canonical_host": True}

    probe = sources.document_identity_probe(ref, text, candidate_context=context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"


def test_consort_layout_split_rejects_and_resolved_title_variant():
    ref = {
        "title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by PubMed"
        ),
        "raw_entry": "Hopewell S, et al. The quality of reports of randomised trials. BMJ. 2010.",
        "ay_surname": "hopewell",
        "year": 2010,
    }
    resolved = {
        "matched_title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed and PubMed"
        )
    }
    text = (
        resolved["matched_title"]
        + "\nSally Hopewell et al.\nBMJ 2010\nAbstract\nReadable paper body."
    )
    context = {"title": ref["title"], "year": 2010, "canonical_host": True}

    probe = sources.document_identity_probe(ref, text, resolved, context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"
    assert probe["expected_title_source"] == "citation"


def test_consort_layout_split_rejects_substantively_wrong_resolved_title():
    ref = {
        "title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by PubMed"
        ),
        "raw_entry": "Hopewell S, et al. The quality of reports of randomised trials. BMJ. 2010.",
        "ay_surname": "hopewell",
        "year": 2010,
    }
    resolved = {
        "matched_title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by MEDLINE"
        )
    }
    text = (
        resolved["matched_title"]
        + "\nSally Hopewell et al.\nBMJ 2010\nAbstract\nReadable paper body."
    )
    context = {"title": ref["title"], "year": 2010, "canonical_host": True}

    probe = sources.document_identity_probe(ref, text, resolved, context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"
    assert probe["expected_title_source"] == "citation"


def test_consort_layout_split_does_not_use_resolved_variant_with_context_conflict():
    ref = {
        "title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by PubMed"
        ),
        "raw_entry": "Hopewell S, et al. The quality of reports of randomised trials. BMJ. 2010.",
        "ay_surname": "hopewell",
        "year": 2010,
    }
    resolved = {
        "matched_title": (
            "The quality of reports of randomised trials in 2000 and 2006: comparative "
            "study of articles indexed in PubMed"
        )
    }
    text = (
        resolved["matched_title"]
        + "\nSally Hopewell et al.\nBMJ 2010\nAbstract\nReadable paper body."
    )
    context = {
        "title": ref["title"], "year": 2010, "canonical_host": True,
        "context_conflict": True,
    }

    probe = sources.document_identity_probe(ref, text, resolved, context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"
    assert probe["expected_title_source"] == "citation"


def test_consort_layout_split_requires_canonical_context_title_to_match_resolution():
    ref = {
        "title": (
            "The quality of reports of randomised trials in 2000 and 2006: a comparative "
            "study of articles indexed by PubMed"
        ),
        "raw_entry": "Hopewell S, et al. The quality of reports of randomised trials. BMJ. 2010.",
        "ay_surname": "hopewell",
        "year": 2010,
    }
    resolved = {
        "matched_title": (
            "The quality of reports of randomised trials in 2000 and 2006: comparative "
            "study of articles indexed in PubMed"
        )
    }
    text = (
        resolved["matched_title"]
        + "\nSally Hopewell et al.\nBMJ 2010\nAbstract\nReadable paper body."
    )
    context = {
        "title": "A different record title",
        "year": 2010,
        "canonical_host": True,
        "identifiers": {"doi": "10.1136/bmj.c723", "pmcid": "PMC2844941", "pmid": "20332510"},
    }

    probe = sources.document_identity_probe(ref, text, resolved, context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"
    assert probe["expected_title_source"] == "citation"


def test_consort_layout_split_rejects_missing_substantive_title_word():
    ref = {
        "title": "CONSORT 2010 Explanation and Elaboration: updated guidelines for reporting parallel group randomised trials",
        "raw_entry": "Moher D, et al. CONSORT 2010 Explanation and Elaboration. BMJ. 2010.",
        "ay_surname": "moher",
        "year": 2010,
    }
    text = (
        "CONSORT 2010 Explanation and Elaboration: updated guidelines for reporting "
        "parallel group trials\nDavid Moher et al.\nBMJ 2010\nAbstract\nReadable body."
    )
    context = {"title": ref["title"], "year": 2010, "canonical_host": True}

    probe = sources.document_identity_probe(ref, text, candidate_context=context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"


def test_consort_layout_split_rejects_reordered_substantive_title_words():
    ref = {
        "title": "CONSORT 2010 Explanation and Elaboration: updated guidelines for reporting parallel group randomised trials",
        "raw_entry": "Moher D, et al. CONSORT 2010 Explanation and Elaboration. BMJ. 2010.",
        "ay_surname": "moher",
        "year": 2010,
    }
    text = (
        "CONSORT 2010 Explanation and Elaboration: updated guidelines for reporting "
        "group parallel randomised trials\nDavid Moher et al.\nBMJ 2010\nAbstract\nReadable body."
    )
    context = {"title": ref["title"], "year": 2010, "canonical_host": True}

    probe = sources.document_identity_probe(ref, text, candidate_context=context)

    assert probe["ok"] is False
    assert probe["reason_code"] == "title_tokens_dispersed"
