#!/usr/bin/env python3
# tests/test_report_html_render.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure rendering checks for the self-contained human HTML report."""
from tests._bootstrap import *  # noqa: F401,F403

from core.report.human import HumanReportProjection, render_human_report
from core.report.human.assets import default_asset_root
from core.report.human.privacy import contains_local_path, sanitize_local_paths


def _projection(text="A claim"):
    return HumanReportProjection({
        "schema_version": 2,
        "manuscript": {"title": "Test manuscript"},
        "execution": {"debug_mode": False, "debug_labels": []},
        "overview": {
            "claims_with_crediting_support": 1,
            "claims_total": 1,
            "references_cited": 1,
            "references_total": 1,
            "pairs_completed": 1,
            "pairs_total": 1,
            "pairs_by_semantic_outcome": {"supports": 1},
            "assessment": {
                "state": "green", "hard_findings": 0,
                "review_findings": 0, "minor_findings": 0,
                "technical_findings": 0, "reason_codes": [],
            },
        },
        "attention": [],
        "configuration": {"verify_runtime": {}},
        "models": {"by_provider_model_role": [], "totals": {}},
        "claims": [{"claim": {"id": "C1", "sentence": text, "context_window": "Context"}, "ref_ids": ["R1"], "pair_ids": []}],
        "sources": [{"reference": {"id": "R1", "ref_number": 1, "raw_entry": "Reference", "doi": "10.1000/example"}, "resolve": {"status": "resolved"}, "manifest_entries": [{"tier": "full_text", "selected_for_verification": True}], "current_text_availability": "fulltext", "claim_ids": ["C1"]}],
        "pairs": [{"claim_id": "C1", "ref_id": "R1", "scope": "fulltext_complete", "operational_status": "accepted", "current_text_availability": "fulltext", "verification_basis": "full_text", "decision": {"outcome": "supports", "supported_content": "The central proposition.", "unsupported_content": None, "narrative_reason": "The source states the result.", "explanation": "The central proposition follows from the recorded result."}, "verification": {"semantic_outcome": "supports", "assurance": "jury2_accepted", "scope": "fulltext_complete"}, "dispatch_attempts": [{"provider_id": "provider", "model_id": "model"}]}],
        "diagnostics": {},
    })


class TestHumanHtmlRender(unittest.TestCase):
    def test_the_summary_is_sealed_with_the_page_without_changing_projection(self):
        import hashlib
        import json
        from core.report.human.sealing import parse_html_seal, seal_html_body

        projection = _projection()
        original = render_human_report(projection)
        summary = {"language": "it", "observations": [{
            "text": "Risultato registrato <script>non eseguire</script>.",
            "evidence": [{"kind": "pair", "claim_id": "C1", "ref_id": "R1", "scope": "fulltext_complete"}],
        }]}
        metadata = {"backend": "fixture", "model": "model", "revision": 1}
        derived = render_human_report(projection, locale="it", ai_summary=summary, ai_summary_metadata=metadata)
        payload = json.loads(derived.body.split('<script id="cv-data" type="application/json">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(payload["projection"], projection.as_dict())
        self.assertEqual(derived.projection_sha256, original.projection_sha256)
        self.assertEqual(payload["ai_summary"], summary)
        self.assertEqual(payload["ai_summary_metadata"], metadata)
        self.assertNotIn("<script>non eseguire</script>", derived.body)
        expected = hashlib.sha256(json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        self.assertEqual(derived.ai_summary_sha256, expected)
        seal = parse_html_seal(seal_html_body(derived, b"verified report"))
        self.assertEqual(seal["ai_summary_sha256"], expected)
        self.assertNotEqual(seal["schema"], parse_html_seal(seal_html_body(original, b"verified report"))["schema"])
        self.assertIsNone(original.ai_summary_sha256)
        self.assertNotIn('"ai_summary":', original.body)
        with self.assertRaisesRegex(ValueError, "completed"):
            render_human_report(projection, preview=True, ai_summary=summary)

    def test_sidebar_uses_embedded_logo_instead_of_text_wordmark(self):
        import base64
        import json

        from core.report.human.assets import default_asset_root

        root = default_asset_root()
        logo = (root / "logo.svg").read_text(encoding="utf-8")
        rendered = render_human_report(_projection())
        payload = rendered.body.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        data = json.loads(payload)

        self.assertEqual(
            base64.b64decode(data["brand_logo"].removeprefix(
                "data:image/svg+xml;base64,"
            )).decode("utf-8"),
            logo,
        )
        self.assertIn("logo.svg", rendered.asset_sha256)
        self.assertIn("font-src data:", rendered.body)

        source = (root / "app.js").read_text(encoding="utf-8")
        styles = (root / "app.css").read_text(encoding="utf-8")
        self.assertIn(
            'el("img", {class: "cv-brand-logo", src: state.brand_logo, '
            'alt: t("app.brand")})',
            source,
        )
        self.assertNotIn('el("strong", {}, t("app.brand"))', source)
        self.assertIn(".cv-brand-logo", styles)
        self.assertIn('el("button", {type: "button", class: "cv-brand", "aria-label": t("nav.overview")})', source)
        self.assertIn('brand.addEventListener("click", () => { setNavigationOpen(false); navigate("overview"); });', source)
        self.assertIn(".cv-brand:hover {", styles)
        self.assertIn(".cv-brand:active {", styles)

    def test_rendering_is_deterministic_and_embeds_all_assets(self):
        first = render_human_report(_projection())
        second = render_human_report(_projection())

        self.assertEqual(first, second)
        self.assertEqual(first.locale, "en")
        self.assertIn('"initial_locale":"en"', first.body)
        self.assertIn("application/json", first.body)
        self.assertIn("nav.overview", first.body)
        self.assertNotIn("src=", first.body)
        self.assertNotIn("<link", first.body)
        self.assertNotIn("@import", first.body)
        self.assertNotIn("fetch(", first.body)
        self.assertIn("locales/en.json", first.asset_sha256)
        self.assertIn("themes/high_contrast.json", first.asset_sha256)

    def test_method_and_configuration_is_only_rendered_by_its_own_route(self):
        source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
        overview = source.split("const overview = () => {", 1)[1].split(
            "const configuration = () => {", 1
        )[0]

        self.assertNotIn("configuration()", overview)
        self.assertIn("method: configuration", source)

    def test_elevated_issue_absence_copy_preserves_incomplete_identity_context(self):
        import json

        root = default_asset_root()
        source = (root / "app.js").read_text(encoding="utf-8")
        self.assertIn(
            'concern.basis === "complete_issue_absence_with_incomplete_identity_checks"',
            source,
        )
        for language, phrase in (
            ("en", "identity checks remain incomplete"),
            ("it", "controlli d'identità sono incompleti"),
        ):
            catalog = json.loads(
                (root / "locales" / f"{language}.json").read_text(encoding="utf-8")
            )
            copy = catalog["messages"][
                "attention.elevated_issue_absence_incomplete_checks_copy"
            ]
            self.assertIn(phrase, copy)
            self.assertIn("{resolver}", copy)
            self.assertIn("{coordinates}", copy)
            self.assertIn(
                "status.springer_complete_issue", catalog["messages"],
            )

    def test_review_label_copy_is_bilingual_and_non_diagnostic(self):
        import json

        root = default_asset_root()
        source = (root / "app.js").read_text(encoding="utf-8")
        self.assertIn('label.code === "no_compatible_article_at_cited_coordinates"', source)
        self.assertIn('label.code === "incomplete_bibliographic_source"', source)
        for language, phrases in (
            ("en", ("independent identity searches", "not proof")),
            ("it", ("ricerche indipendenti dell'identità", "non prova")),
        ):
            messages = json.loads(
                (root / "locales" / f"{language}.json").read_text(encoding="utf-8")
            )["messages"]
            for key in (
                "review_label.completed_searches_copy",
                "review_label.coordinate_copy",
            ):
                self.assertIn("{providers}", messages[key])
                self.assertTrue(any(phrase in messages[key] for phrase in phrases))
            self.assertIn("{resolver}", messages["review_label.coordinate_copy"])
            self.assertTrue(any(
                phrase in messages["review_label.incomplete_bibliographic_source_copy"]
                for phrase in ("not proof", "non prova")
            ))
            self.assertIn("not proof" if language == "en" else "non prova", messages["review_label.incomplete_bibliographic_source_copy"])

    def test_review_labels_have_clickable_metrics_filters_and_triage(self):
        import json

        root = default_asset_root()
        source = (root / "app.js").read_text(encoding="utf-8")
        for code in (
            "not_found_after_completed_searches",
            "no_compatible_article_at_cited_coordinates",
            "incomplete_bibliographic_source",
        ):
            self.assertIn(f'params: {{review: "{code}"}}', source)
            self.assertIn(f'{{value: "{code}", label: "status.{code}"}}', source)
        self.assertIn('name: "review", label: "filter.bibliographic_review", get: () => "", fixed: true', source)
        self.assertIn(
            "bibliographicReviewLabels(item).some(label => label.code === selected)",
            source,
        )
        self.assertIn("attention.bibliographic_review_title", source)
        self.assertIn("cv-review-label-badges", source)
        self.assertIn("!bibliographicReviewLabels(item).length", source)
        self.assertNotIn(
            'label: "column.bibliographic_review", value: item => bibliographicReviewLabels(item).map',
            source,
        )
        for language, expected in (
            ("en", "Bibliographic review"),
            ("it", "Revisione bibliografica"),
        ):
            messages = json.loads(
                (root / "locales" / f"{language}.json").read_text(encoding="utf-8")
            )["messages"]
            self.assertEqual(messages["filter.bibliographic_review"], expected)
            self.assertIn("attention.bibliographic_review_title", messages)

    def test_completed_search_miss_badges_are_visually_prominent(self):
        styles = (default_asset_root() / "app.css").read_text(encoding="utf-8")
        self.assertIn(
            ".cv-badge.cv-bibliographic_review_required, .cv-badge.cv-elevated_bibliographic_suspicion, .cv-badge.cv-not_found_after_completed_searches, .cv-badge.cv-no_compatible_article_at_cited_coordinates, .cv-badge.cv-not_found_in_completed_searches { background: var(--cv-warning-soft); border: 2px solid var(--cv-warning); color: var(--cv-negative); font-weight: 850; padding: 3px 8px; }",
            styles,
        )
        self.assertIn(
            ".cv-badge.cv-unresolved, .cv-badge.cv-no_outcome, .cv-badge.cv-non_decidable, .cv-badge.cv-incomplete_bibliographic_source, .cv-badge.cv-access_blocked_no_text, .cv-badge.cv-retrieval_blocked_identity_uncertain { background: var(--cv-purple-soft); color: var(--cv-purple); }",
            styles,
        )

    def test_review_labels_replace_the_empty_concern_summary(self):
        import json

        root = default_asset_root()
        source = (root / "app.js").read_text(encoding="utf-8")
        self.assertIn("const verdictBadge = item => {", source)
        self.assertNotIn("bibliographicAssessmentBadge", source)
        self.assertIn('label: "column.bibliographic_verdict", value: verdictBadge', source)
        for language, assessment, evidence, empty in (
            ("en", "Bibliographic verdict", "Evidence requiring review", "No deterministic finding"),
            ("it", "Esito bibliografico", "Evidenze da riesaminare", "Nessun rilievo deterministico"),
        ):
            messages = json.loads(
                (root / "locales" / f"{language}.json").read_text(encoding="utf-8")
            )["messages"]
            self.assertEqual(messages["column.bibliographic_verdict"], assessment)
            self.assertEqual(messages["column.bibliographic_review"], evidence)
            self.assertEqual(messages["status.none"], empty)
            self.assertIn("status.bibliographic_review_required", messages)

    def test_rendered_source_availability_and_verification_basis_remain_distinct(self):
        import json

        projection = _projection()
        projection.value["sources"][0]["current_text_availability"] = "absent"
        projection.value["pairs"][0].update({
            "current_text_availability": "absent",
            "verification_basis": "full_text",
            "operational_status": "accepted",
        })
        rendered = render_human_report(projection)
        payload = rendered.body.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        data = json.loads(payload)

        self.assertEqual(data["projection"]["sources"][0]["current_text_availability"], "absent")
        self.assertEqual(data["projection"]["pairs"][0]["current_text_availability"], "absent")
        self.assertEqual(data["projection"]["pairs"][0]["verification_basis"], "full_text")
        self.assertEqual(data["projection"]["pairs"][0]["operational_status"], "accepted")

    def test_rendered_pair_payload_keeps_scope_structured_reasons_and_complete_explanation(self):
        import json

        rendered = render_human_report(_projection())
        payload = rendered.body.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        pair = json.loads(payload)["projection"]["pairs"][0]

        self.assertEqual(pair["scope"], "fulltext_complete")
        self.assertEqual(pair["decision"]["supported_content"], "The central proposition.")
        self.assertEqual(pair["decision"]["narrative_reason"], "The source states the result.")
        self.assertEqual(
            pair["decision"]["explanation"],
            "The central proposition follows from the recorded result.",
        )
        self.assertEqual(pair["current_text_availability"], "fulltext")
        self.assertEqual(pair["verification_basis"], "full_text")
        self.assertEqual(pair["operational_status"], "accepted")

    def test_provenance_preserves_applied_interventions_and_lineage_without_cli_guidance(self):
        import json
        import shutil
        import subprocess

        harness = r"""
const {reportState,runReport} = require("./tests/report/report-browser.cjs");
const guidance = [{
  action:"correct_identity", code:"hard.source.identifier_mismatch",
  child_run_command:"callimachus legacy-child-template",
  child_run_routes:[{route_id:"test-route",child_start_command:"callimachus legacy-start-template",
    commands:["callimachus legacy-answer-template"]}]
}];
const records = {
  interventions:[{kind:"source_identity_attestation",effect:"operator_identity_attestation",
    admission_classification:"local_operator_unattested",task_id:"recorded-task",answer_id:"recorded-answer",
    claim_id:"recorded-claim",ref_id:"recorded-reference",source_id:"recorded-source",action:"attest_identity",
    applied_at:"2026-11-22T09:30:00Z"}],
  child_run:{run_origin:"remediation",parent_run_id:"recorded-parent",provenance:true}
};
const result = {};
for (const [caseName,extra] of [["guidanceOnly",{}],["recorded",records]]) {
  const state=reportState("en",{remediation:{guidance,...extra}});
  result[caseName] = runReport(state,"#overview",async () => {
    const views = {};
    for (const chapter of ["overview","claims","sources","pairs","method","diagnostics","provenance"]) {
      if (location.hash !== "#"+chapter) {
        const changed=new Promise(resolve=>window.addEventListener("hashchange",resolve,{once:true}));
        location.hash=chapter;
        await changed;
      }
      const content = document.getElementById("chapter-"+chapter);
      content.querySelectorAll("details").forEach(detail=>{detail.open=true;});
      views[chapter] = content.innerText;
    }
    return views;
  });
}
process.stdout.write(JSON.stringify(result));
"""
        node = shutil.which("node")
        self.assertIsNotNone(node)
        completed = subprocess.run(
            [node, "-e", harness], cwd=default_asset_root().parents[3],
            capture_output=True, text=True, check=True, timeout=65,
        )
        result = json.loads(completed.stdout)
        for case, views in result.items():
            for chapter, text in views.items():
                with self.subTest(case=case, chapter=chapter):
                    self.assertNotIn("legacy-child-template", text)
                    self.assertNotIn("legacy-start-template", text)
                    self.assertNotIn("legacy-answer-template", text)
                    self.assertNotIn("Correct the reference identity", text)
                    if case == "recorded" and chapter == "provenance":
                        for value in ("User interventions already recorded", "Remediation child lineage",
                                      "recorded-parent", "recorded-task", "recorded-answer", "recorded-source",
                                      "recorded-claim", "recorded-reference", "attest_identity",
                                      "operator identity attestation", "local operator, unattested", "2026-11-22"):
                            self.assertIn(value, text)
                    else:
                        for value in ("User interventions already recorded", "Remediation child lineage",
                                      "recorded-parent", "recorded-task"):
                            self.assertNotIn(value, text)

    def test_source_drawer_says_when_no_full_text_exists(self):
        import json
        import shutil
        import subprocess

        harness = r"""
const {reportState,runReport} = require("./tests/report/report-browser.cjs");
const source = (id, fact) => ({ref_id:id, reference:{id, ref_number:id, title:"Work "+id},
  resolve:{fulltext_exists:false}, no_full_text_exists:fact,
  claim_ids:[], manifest_entries:[], fetch_attempts:[]});
const state = reportState("en", {sources:[source("r1",true), source("r2",false)]});
process.stdout.write(JSON.stringify(runReport(state, "#sources", async () => {
  const views = [];
  for (const row of document.querySelectorAll("#chapter-sources tbody tr")) {
    row.click();
    views.push(document.querySelector(".cv-drawer").textContent.includes("No full text exists for this work."));
    document.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}));
  }
  return views;
})));
"""
        node = shutil.which("node")
        self.assertIsNotNone(node)
        completed = subprocess.run(
            [node, "-e", harness], cwd=default_asset_root().parents[3],
            capture_output=True, text=True, check=True, timeout=120,
        )
        self.assertEqual(json.loads(completed.stdout), [True, False])

    def test_selected_locale_theme_preview_and_hostile_data_are_safe(self):
        rendered = render_human_report(
            _projection("</script><img src=x onerror=alert(1)>"),
            locale="it",
            theme="high_contrast",
            preview=True,
            preview_failures=("gate_failed",),
        )

        self.assertEqual(rendered.locale, "it")
        self.assertEqual(rendered.theme, "high_contrast")
        self.assertIn('"initial_locale":"it"', rendered.body)
        self.assertIn('"initial_theme":"high_contrast"', rendered.body)
        self.assertIn('"preview":true', rendered.body)
        self.assertIn("gate_failed", rendered.body)
        self.assertNotIn("</script><img", rendered.body)
        self.assertIn("\\u003c/script\\u003e", rendered.body)

    def test_unknown_locale_or_theme_fails_closed(self):
        with self.assertRaises(ValueError):
            render_human_report(_projection(), locale="missing")
        with self.assertRaises(ValueError):
            render_human_report(_projection(), theme="missing")

    def test_renderer_rejects_a_manually_constructed_projection_with_local_paths(self):
        for path in (
            "/private/input.pdf", r"C:\private\input.pdf", "C:/private/input.pdf",
            r"\\host\share\input.pdf", "file:///private/input.pdf",
        ):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "local path"):
                render_human_report(_projection(path))

    def test_privacy_detects_posix_paths_after_diagnostic_punctuation(self):
        for value, expected in (
            ("diagnostic-/private/input.pdf", "diagnostic-%(o)s"),
            ("x]/private/input.pdf", "x]%(o)s"),
            ("x./private/input.pdf", "x.%(o)s"),
            ("(/private/input.pdf", "(%(o)s"),
            ("`/private/input.pdf", "`%(o)s"),
            ("x{/private/input.pdf", "x{%(o)s"),
            ("x}/private/input.pdf", "x}%(o)s"),
            ("HTTP {success}/{calls}/private/input.pdf", "HTTP {success}/{calls}%(o)s"),
            ("//private/input.pdf", "%(o)s"),
            ("///private/input.pdf", "%(o)s"),
            ("////host/share/private.pdf", "%(o)s"),
            ("{///private/input.pdf}", "{%(o)s"),
            ("HTTP {success}/{calls}///private/input.pdf", "HTTP {success}/{calls}%(o)s"),
            ("/", "%(o)s"),
        ):
            with self.subTest(value=value):
                self.assertTrue(contains_local_path(value))
                sanitized = sanitize_local_paths(value)
                self.assertEqual(sanitized, expected % {"o": "[local path omitted]"})
                self.assertFalse(contains_local_path(sanitized))

        for value in (
            "privacy and/or trade",
            "privacy and//or trade",
            "</section>",
            "HTTP 2xx {success}/{calls}",
            "sources/r1.txt",
            "https://example.test/public/path",
        ):
            with self.subTest(value=value):
                self.assertFalse(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), value)

    def test_privacy_omits_only_the_path_span_and_keeps_manuscript_prose(self):
        # Reviewer S-07: " /word" in prose is not a path; only a real path
        # span is replaced, never the whole sentence.
        prose = (
            "Dosing was 5 mg /kg in the treated arm; the signal /noise ratio and "
            "input/output were stable and/or improved (n = 154 /305) [1].",
            "GET /works/10.1038/nature14539 returned 404",
            "see doi: /10.1038/nature14539",
            "values (/kg) were normalised",
            "see doi.org/10.1038/nature14539",
            "https://example.org/home/page",
            "https://example.org/x?page=2&sort=asc",
        )
        for value in prose:
            with self.subTest(value=value):
                self.assertFalse(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), value)
        self.assertEqual(
            sanitize_local_paths("Config read from /home/jane/thesis/m.pdf today."),
            "Config read from [local path omitted]",
        )
        self.assertEqual(
            sanitize_local_paths("Dosing 5 mg /kg, saved to /tmp/x/out.json ok"),
            "Dosing 5 mg /kg, saved to [local path omitted] ok",
        )
        self.assertEqual(
            sanitize_local_paths({"claim": "the signal /noise ratio", "p": "~/a/m.pdf"}),
            {"claim": "the signal /noise ratio", "p": "[local path omitted]"},
        )

    def test_privacy_detects_paths_the_filter_used_to_miss(self):
        # Reviewer S-08.
        for value in (
            r"\Users\jane\thesis\m.pdf",
            r"\Windows\Temp\x.log",
            r"Users\jane\thesis\m.pdf",
            r"%USERPROFILE%\jane\m.pdf",
            "~jane/thesis/manuscript.pdf",
            "~/thesis/manuscript.pdf",
            "../../jane/thesis/manuscript.pdf",
            "copy\\\\fileserver\\jane\\m.pdf",
            "https://example.org/x?path=/home/jane/m.pdf",
            "https://example.org/x,/home/jane/m.pdf",
            "https://example.org/open?f=file:///home/jane/m.pdf",
            "https://example.org/x?f=C:/Users/jane/m.pdf",
            "path=/home/jane/m.pdf",
            "FileNotFoundError:/home/jane/m.pdf",
        ):
            with self.subTest(value=value):
                self.assertTrue(contains_local_path(value))
                sanitized = sanitize_local_paths(value)
                self.assertNotIn("jane", sanitized)
                self.assertIn("[local path omitted]", sanitized)
        self.assertEqual(
            sanitize_local_paths("see https://example.org/x?path=/home/jane/m.pdf now"),
            "see https://example.org/x?path=[local path omitted] now",
        )
        for value in ("approx ~5/10 patients", "https://example.org/a/b?q=1"):
            with self.subTest(value=value):
                self.assertFalse(contains_local_path(value))

    def test_renderer_rejects_punctuation_prefixed_posix_paths(self):
        for value in (
            "diagnostic-/private/input.pdf",
            "x]/private/input.pdf",
            "x./private/input.pdf",
            "(/private/input.pdf",
            "`/private/input.pdf",
            "x{/private/input.pdf",
            "x}/private/input.pdf",
            "//private/input.pdf",
            "///private/input.pdf",
            "////host/share/private.pdf",
            "{///private/input.pdf}",
            "HTTP {success}/{calls}///private/input.pdf",
            "/",
        ):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "local path"):
                render_human_report(_projection(value))

    def test_renderer_omits_local_paths_from_preview_failures(self):
        rendered = render_human_report(
            _projection(),
            preview=True,
            preview_failures=(
                "Missing file `/private/input.pdf`",
                "https://example.test/public/path",
                "sources/r1.txt",
                "privacy and/or trade",
            ),
        )

        self.assertNotIn("/private/input.pdf", rendered.body)
        self.assertIn("[local path omitted]", rendered.body)
        self.assertIn("https://example.test/public/path", rendered.body)
        self.assertIn("sources/r1.txt", rendered.body)
        self.assertIn("privacy and/or trade", rendered.body)

    def test_client_source_never_uses_unsafe_dynamic_apis(self):
        from core.report.human.assets import default_asset_root

        source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
        for forbidden in ("innerHTML", "insertAdjacentHTML", "eval(", "fetch(", "<script src", "<link"):
            self.assertNotIn(forbidden, source)
        self.assertIn("a11y.locale_selector", source)
        self.assertIn("document.documentElement.lang", source)
        self.assertIn("data.display_title", source)
        self.assertIn("heading.needs_review", source)
        self.assertIn("assessment.hard_findings", source)
        self.assertIn("assessment.minor_findings", source)
        self.assertIn("assessment.technical_findings", source)
        self.assertIn("sources_elevated_bibliographic_suspicion", source)
        self.assertIn("attention.reference_refuted_copy", source)
        self.assertIn("attention.refutation_complete_issue_copy", source)
        self.assertIn("attention.refutation_identifier_not_found_copy", source)
        self.assertIn("assessment.red.bibliographic_copy", source)
        self.assertIn("attention.year_inventory_absence_copy", source)
        self.assertNotIn("attention.elevated_suspicion_copy", source)
        self.assertNotIn("completed_search_misses", source)
        self.assertIn('params: {concern: "strong"}', source)
        self.assertIn("execution.debug_badge", source)
        self.assertIn("cv-debug-banner", source)
        self.assertIn("cv-metric-link", source)
        self.assertIn("navigate(destination.view", source)
        self.assertNotIn('behavior: "smooth"', source)
        self.assertIn("showClaim", source)
        self.assertIn("showSource", source)
        self.assertIn("showPair", source)
        self.assertNotIn(" — ", source)
        self.assertEqual(source.count('class: "cv-eyebrow"'), 1)
        self.assertIn("const filterField", source)
        self.assertIn('class: "cv-filter-field"', source)
        self.assertIn("controls.append(filterField", source)
        self.assertNotIn("pairOutcome", source)
        self.assertIn("parser_sentence_index", source)
        self.assertIn("resolver_attempts", source)
        self.assertIn("fetch_attempts", source)
        self.assertIn("heading.models_configured", source)
        self.assertIn("heading.credentials", source)
        self.assertIn("field.credentials_present", source)
        self.assertIn("field.credentials_used", source)
        self.assertIn("credential.calls", source)
        self.assertIn("credential.channel.${channel}", source)
        self.assertIn('["resolve", "fetch", "search"]', source)
        self.assertIn("credential.warning", source)
        self.assertIn("heading.attempt_history", source)
        self.assertIn("field.evidence_excerpts", source)
        self.assertIn("cv-reason-block", source)
        self.assertIn("heading.source_comparison", source)
        self.assertIn("heading.parsed_search_input", source)
        self.assertIn("heading.resolver_output", source)
        self.assertIn("heading.acquired_text", source)
        self.assertIn("heading.jury2_rejected_attempts", source)
        self.assertIn("field.matched_authors", source)
        self.assertIn("field.matched_venue", source)
        self.assertIn("value.jury2_rejections", source)
        self.assertIn("throw new Error", source)
        self.assertIn("textContent", source)
        self.assertIn("claim.sentence", source)
        self.assertIn("reference.raw_entry", source)
        self.assertIn("verdict_provenance", source)
        self.assertIn("JSON.stringify(record", source)
        self.assertIn('class: "cv-audit"', source)
        self.assertIn("cv-sidebar", source)
        self.assertIn("cv-hero", source)
        self.assertIn("cv-drawer", source)
        self.assertIn("cv-audit", source)
        self.assertIn("assessmentState", source)
        self.assertIn("cv-assessment-", source)
        self.assertIn("summary.run_narrative", source)
        self.assertIn("summary.hero_claims", source)
        self.assertIn("attention.orphan_title", source)
        self.assertIn("attention.serious_source_title", source)
        self.assertIn("claimText", source)
        self.assertIn("sourceLabel", source)
        self.assertNotIn("cv-hero-score", source)
        self.assertNotIn("JSON.stringify(state.projection.diagnostics", source)
        self.assertNotIn("value: item => item.display_id", source)
        self.assertNotIn("value: item => item.claim_display_id", source)
        model_function = source.split("const modelsFor", 1)[1].split("const detailList", 1)[0]
        self.assertNotIn("dispatch_attempts", model_function)

    def test_reader_first_assets_have_matching_locales(self):
        from core.report.human.assets import default_asset_root
        import json
        import re

        root = default_asset_root()
        english = json.loads((root / "locales" / "en.json").read_text(encoding="utf-8"))
        italian = json.loads((root / "locales" / "it.json").read_text(encoding="utf-8"))
        source = (root / "app.js").read_text(encoding="utf-8")

        self.assertEqual(set(english["messages"]), set(italian["messages"]))
        literal_keys = set(re.findall(r'\bt\("([a-z][a-z0-9_.-]+)"', source))
        self.assertFalse({key for key in literal_keys if not key.endswith(".")} - set(english["messages"]))
        for key in (
            "summary.hero_claims",
            "attention.unconfirmed_title",
            "attention.table_only_title",
            "regime.maximum",
            "heading.claim_considered",
            "heading.source_acquisition",
            "attention.jury1_guard",
            "attention.items_count",
            "attention.orphan_title",
            "attention.serious_source_title",
            "field.evidence_excerpts",
            "field.terminal_cause",
            "heading.attempt_history",
            "heading.credentials",
            "field.credentials_present",
            "field.credentials_used",
            "credential.calls",
            "credential.warning",
            "status.jury1_guard",
            "status.identifier_mismatch",
            "assessment.green.title",
            "assessment.yellow.title",
            "assessment.red.title",
            "assessment.minor_findings",
            "assessment.technical_findings",
            "execution.debug_badge",
            "execution.debug_title",
            "action.open_metric",
            "filter.identity_not_confirmed",
            "summary.run_narrative",
            "summary.outcome_supports",
            "summary.outcome_related",
            "attention.partial_title",
            "heading.model_timeline",
            "heading.rejected_proposals",
            "heading.jury2_rejected_attempts",
            "heading.audit",
            "heading.source_comparison",
            "heading.parsed_search_input",
            "heading.resolver_output",
            "heading.acquired_text",
            "field.parsed_first_author",
            "field.matched_authors",
            "field.matched_venue",
            "field.match_score",
            "field.title_overlap",
            "field.source_location",
            "value.first_author_only",
            "value.jury2_rejections",
        ):
            self.assertIn(key, english["messages"])

    def test_orphan_citations_are_distinguished_from_claim_outcome_and_other_verdicts(self):
        import json
        from core.report.human.projection import build_human_report_projection

        root = default_asset_root()
        source = (root / "app.js").read_text(encoding="utf-8")
        styles = (root / "app.css").read_text(encoding="utf-8")
        view = build_human_report_projection({
            "parse_effective": {
                "manuscript": {"id": "run"},
                "claims": [{"id": "c1", "sentence": "A claim [1].", "marker_raw": "[1]"}],
                "references": [{"id": "r1", "ref_number": 1, "raw_entry": "A source"}],
                "citations": [
                    {"claim_id": "c1", "ref_id": "r1", "ref_number": 1},
                    {"claim_id": "c1", "ref_id": None, "marker_raw": "[missing]"},
                    {"claim_id": "c1", "ref_id": None, "marker_raw": "[ambiguous]", "candidate_ref_ids": ["r1"]},
                ],
            },
            "verification_projection": [{
                "claim_id": "c1", "ref_id": "r1", "scope": "fulltext_complete",
                "semantic_outcome": "supports", "result_class": "positive",
                "crediting": True, "operational_complete": True,
            }],
        })
        rendered = render_human_report(view)
        payload = rendered.body.split('<script id="cv-data" type="application/json">', 1)[1].split("</script>", 1)[0]
        projected = json.loads(payload)["projection"]
        self.assertEqual(projected["overview"]["orphan_citations"], 1)
        self.assertEqual(projected["pairs"][0]["verification"]["semantic_outcome"], "supports")
        self.assertEqual({row["reason"] for row in projected["attention"] if row["entity"] == "citation"},
                         {"orphan", "ambiguous"})
        self.assertEqual(len(projected["claims"][0]["citations"]), 3)
        for key in ("heading.orphan_citations", "heading.ambiguous_citations",
                    "attention.orphan_title", "attention.ambiguous_title", "attention.orphan_verdict_scope"):
            self.assertIn(key, source)
        self.assertIn(".cv-badge.cv-orphan {", styles)
        self.assertIn(".cv-badge.cv-ambiguous {", styles)
        self.assertIn(".cv-orphan-card {", styles)

        english = json.loads((root / "locales" / "en.json").read_text(encoding="utf-8"))["messages"]
        italian = json.loads((root / "locales" / "it.json").read_text(encoding="utf-8"))["messages"]
        self.assertEqual(set(english), set(italian))
        self.assertIn("{citation}", english["attention.orphan_copy"])
        self.assertIn("{citation}", english["attention.ambiguous_copy"])
        self.assertIn("marker", english["attention.orphan_marker_copy"])
        self.assertIn("altre citazioni", italian["attention.orphan_verdict_scope"])

    def test_pair_reasons_reuse_the_overview_semantic_classes(self):
        projection = _projection()
        pair = projection.value["pairs"][0]
        pair["decision"].update({
            "unsupported_content": "The proposed magnitude was not established.",
            "narrative_reason": "The result is limited to the measured sample.",
        })
        rendered = render_human_report(projection)
        payload = rendered.body.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        projected_pair = json.loads(payload)["projection"]["pairs"][0]

        self.assertEqual(
            projected_pair["decision"]["unsupported_content"],
            "The proposed magnitude was not established.",
        )
        self.assertEqual(
            projected_pair["decision"]["narrative_reason"],
            "The result is limited to the measured sample.",
        )

    def test_claim_pair_verdict_buttons_use_outcome_semantics_and_interaction_states(self):
        root = default_asset_root()
        source = (root / "app.js").read_text(encoding="utf-8")
        show_claim = source.split("const showClaim", 1)[1].split("const resolveText", 1)[0]
        styles = (root / "app.css").read_text(encoding="utf-8")

        self.assertIn(
            'class: `cv-structured-item cv-verdict-card cv-pair-verdict ${classFor(outcome(pair))}`',
            show_claim,
        )
        self.assertIn(
            ".cv-pair-verdict { appearance: none; background: var(--cv-semantic-soft, var(--cv-surface-bg));",
            styles,
        )
        self.assertIn(".cv-pair-verdict:hover {", styles)
        self.assertIn(".cv-pair-verdict:active {", styles)
        self.assertIn(".cv-pair-verdict:focus-visible { outline: 3px solid var(--cv-focus);", styles)
        self.assertIn(
            ".cv-supports { --cv-semantic-color: var(--cv-positive); --cv-semantic-soft: var(--cv-positive-soft); }",
            styles,
        )

    def test_source_identity_summary_separates_work_identity_and_identifier_errors(self):
        import copy
        import json
        import shutil
        import subprocess

        from core.report.markdown.existence_labels import identity_confirmation_withdrawn

        projection = _projection()
        base_source = projection.value["sources"][0]

        def source_item(
            source_id, title, resolve_status, *, identity_status=None,
            adjudication_outcome=None, recovered=False, retracted=False,
            operator_attested=False, review_labels=None, tag=None,
        ):
            item = copy.deepcopy(base_source)
            item["reference"] = {
                "id": source_id,
                "ref_number": 1,
                "raw_entry": title,
                "title": title,
                "doi": "10.1000/example",
            }
            item["display_id"] = source_id
            item["resolve"] = {"status": resolve_status}
            if identity_status is not None:
                item["resolve"]["evidence_profile"] = {
                    "bibliographic_adjudication": {
                        "identity_status": identity_status,
                        "check_status": "complete",
                        "outcome": adjudication_outcome or identity_status,
                    },
                }
            if tag:
                item["resolve"]["reference_status_tag"] = tag
            if recovered:
                item["resolve"]["identifier_error_recovered"] = True
            if retracted:
                item["resolve"]["retracted"] = True
                item["cited_work_retracted"] = True
            item["manifest_entries"] = [{
                "tier": "full_text",
                "selected_for_verification": True,
                **({"identity_status": "operator_attested"} if operator_attested else {}),
            }]
            item["bibliographic_review_labels"] = review_labels or []
            item.pop("identity_confirmed_automatically", None)
            if identity_confirmation_withdrawn(item["resolve"], item["reference"]):
                item["identity_confirmed_automatically"] = False
            return item

        source_cases = [
            source_item(
                "SRC-ATTESTED-MISSING", "Operator attested", "not_found",
                identity_status="not_identified", adjudication_outcome="refuted",
                operator_attested=True,
                review_labels=[{"code": "not_found_after_completed_searches", "providers": ["crossref"]}],
            ),
            source_item(
                "SRC-ATTESTED-RESOLVED", "Operator attested resolved", "resolved",
                identity_status="not_identified", adjudication_outcome="refuted",
                operator_attested=True,
            ),
            source_item(
                "SRC-RECOVERED", "Recovered identity", "not_found",
                identity_status="identified_with_errors", adjudication_outcome="identified_with_errors",
                recovered=True,
                review_labels=[{"code": "hard_identifier_error", "providers": ["doi.org"]}],
            ),
            source_item(
                "SRC-UNCONFIRMED", "Unconfirmed recovery marker", "not_found",
                identity_status="not_identified", adjudication_outcome="refuted", recovered=True,
            ),
            source_item(
                "SRC-REFUTED", "Refuted identity", "not_found",
                identity_status="not_identified", adjudication_outcome="refuted",
            ),
            source_item("SRC-LEGACY-RESOLVED", "Legacy resolved", "resolved", tag="verified"),
            source_item(
                "SRC-NOT-ACCEPTED", "Identified but labelled not verified", "resolved",
                identity_status="identified", adjudication_outcome="identified",
                tag="weak_metadata_match",
            ),
            source_item(
                "SRC-WEAK-RESOLVED", "Uncorroborated resolved candidate", "resolved",
                identity_status="not_identified", adjudication_outcome="not_corroborated",
            ),
            source_item(
                "SRC-LEGACY-MISSING", "Legacy missing", "not_found_after_completed_searches",
            ),
            source_item(
                "SRC-RETRACTED", "Identified retracted work", "resolved",
                identity_status="identified", adjudication_outcome="identified", retracted=True,
            ),
        ]
        projection.value["sources"] = source_cases

        rendered = render_human_report(projection)
        payload = rendered.body.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        data = json.loads(payload)
        projected_sources = {
            item["display_id"]: item for item in data["projection"]["sources"]
        }
        app_path = default_asset_root() / "app.js"
        app = app_path.read_text(encoding="utf-8")
        styles = (default_asset_root() / "app.css").read_text(encoding="utf-8")
        show_source = app.split("const showSource", 1)[1].split("const table", 1)[0]

        node = shutil.which("node")
        if node is None:
            self.fail("Node.js is required to exercise the report's actual app.js rendering")
        harness = r"""
const fs = require("node:fs");
const {runReport} = require("./tests/report/report-browser.cjs");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const results = runReport(payload.data, payload.routes[0], async routes => {
  const result = {};
  for (const route of routes) {
    if (location.hash !== route) {
      const loaded = new Promise(resolve => window.addEventListener("hashchange",resolve,{once:true}));
      location.hash = route;
      await loaded;
    }
    const table = document.querySelector("#chapter-sources table");
    const identity = [...table.tHead.rows[0].cells].findIndex(cell => cell.textContent === "Identity");
    if (identity < 0) throw Error("Missing identity column");
    result[route] = [...table.tBodies[0].rows].map(row => {
      const cells = [...row.cells].map(cell => cell.textContent.trim());
      return {cells,identity:cells[identity]};
    });
  }
  return result;
},payload.routes);
process.stdout.write(JSON.stringify(results));
"""
        routes = [
            "#sources",
            "#sources?identity=identified",
            "#sources?identity=confirmed",
            "#sources?identity=not_confirmed",
            "#sources?identity=retracted",
            "#sources?identity=resolved",
        ]
        completed = subprocess.run(
            [node, "-e", harness],
            input=json.dumps({"data": data, "routes": routes}),
            cwd=app_path.parents[4],
            capture_output=True,
            text=True,
            check=True,
            timeout=150,
        )
        rows_by_route = json.loads(completed.stdout)

        def row_for(route, source_id):
            return next(
                row for row in rows_by_route[route]
                if source_id in row["cells"][0]
            )

        def ids_for(route):
            return {
                source_id for source_id in (item["display_id"] for item in source_cases)
                if any(source_id in row["cells"][0] for row in rows_by_route[route])
            }

        self.assertEqual(
            projected_sources["SRC-ATTESTED-MISSING"]["manifest_entries"][0]["identity_status"],
            "operator_attested",
        )
        self.assertEqual(
            projected_sources["SRC-ATTESTED-MISSING"]["resolve"]["status"],
            "not_found",
        )
        self.assertEqual(
            projected_sources["SRC-ATTESTED-MISSING"]["bibliographic_review_labels"][0]["code"],
            "not_found_after_completed_searches",
        )
        self.assertEqual(
            projected_sources["SRC-RECOVERED"]["resolve"]["status"], "not_found"
        )
        self.assertEqual(
            projected_sources["SRC-RECOVERED"]["resolve"]["evidence_profile"]
            ["bibliographic_adjudication"]["identity_status"],
            "identified_with_errors",
        )
        recovered = row_for("#sources", "SRC-RECOVERED")
        self.assertEqual(recovered["identity"], "Identified")
        self.assertEqual(recovered["cells"][2], "Hard identifier error")
        self.assertNotIn("Identified", row_for("#sources", "SRC-UNCONFIRMED")["identity"])
        self.assertNotIn("Identified", row_for("#sources", "SRC-REFUTED")["identity"])
        self.assertIn("Text supplied by the user", row_for("#sources", "SRC-ATTESTED-MISSING")["identity"])
        self.assertIn("Text supplied by the user", row_for("#sources", "SRC-ATTESTED-RESOLVED")["identity"])
        self.assertIn("Resolved", row_for("#sources", "SRC-LEGACY-RESOLVED")["identity"])
        self.assertEqual(row_for("#sources", "SRC-WEAK-RESOLVED")["identity"], "Not automatically confirmed")
        self.assertEqual(row_for("#sources", "SRC-NOT-ACCEPTED")["identity"], "Not automatically confirmed")
        self.assertNotIn("Identified", row_for("#sources", "SRC-LEGACY-MISSING")["identity"])
        self.assertSetEqual(
            ids_for("#sources?identity=identified"),
            {"SRC-RECOVERED", "SRC-RETRACTED"},
        )
        self.assertSetEqual(
            ids_for("#sources?identity=confirmed"),
            {"SRC-RECOVERED", "SRC-LEGACY-RESOLVED", "SRC-RETRACTED"},
        )
        self.assertSetEqual(
            ids_for("#sources?identity=not_confirmed"),
            {"SRC-ATTESTED-MISSING", "SRC-ATTESTED-RESOLVED", "SRC-UNCONFIRMED", "SRC-REFUTED", "SRC-LEGACY-MISSING", "SRC-WEAK-RESOLVED",
             "SRC-NOT-ACCEPTED"},
        )
        self.assertSetEqual(
            ids_for("#sources?identity=retracted"), {"SRC-RETRACTED"}
        )
        self.assertSetEqual(
            ids_for("#sources?identity=resolved"), {"SRC-LEGACY-RESOLVED"}
        )
        self.assertIn('"field.identity", add(badge(resolve.status)', show_source)
        self.assertIn("reviewLabels.map(reviewLabelText)", show_source)
        self.assertIn('"field.bibliographic_verdict_notes", verdictNotes(item)', show_source)
        self.assertIn(
            "audit({ref_id: item.reference.id, resolve, manifest_entries: item.manifest_entries, fetch_attempts: item.fetch_attempts})",
            show_source,
        )
        self.assertIn(
            ".cv-badge.cv-operator_attested { background: var(--cv-positive-soft); color: var(--cv-positive); }",
            styles,
        )

        for language, expected in (
            ("en", "Text supplied by the user"),
            ("it", "Testo fornito dall'utente"),
        ):
            messages = json.loads(
                (default_asset_root() / "locales" / f"{language}.json").read_text(encoding="utf-8")
            )["messages"]
            self.assertEqual(messages["status.operator_attested"], expected)

    def test_source_drawer_keeps_parsed_resolved_and_acquired_facts_separate(self):
        from core.report.human.assets import default_asset_root

        source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
        show_source = source.split("const showSource", 1)[1].split("const table", 1)[0]

        self.assertIn('comparisonPanel("heading.parsed_search_input"', show_source)
        self.assertIn('["field.parsed_first_author", reference.ay_surname]', show_source)
        self.assertIn('comparisonPanel("heading.resolver_output"', show_source)
        self.assertIn('["field.matched_title", resolve.matched_title || candidate.title]', show_source)
        self.assertIn('["field.matched_authors", matchedAuthors]', show_source)
        self.assertIn('["field.matched_venue", match.matched_venue]', show_source)
        self.assertIn('comparisonPanel("heading.acquired_text"', show_source)
        acquired_panel = show_source.split('comparisonPanel("heading.acquired_text"', 1)[1].split('"cv-comparison-wide"', 1)[0]
        self.assertNotIn("resolve.matched_title", acquired_panel)
        self.assertNotIn("matchedAuthors", acquired_panel)
        self.assertNotIn("match.matched_venue", acquired_panel)
        self.assertIn('t("value.first_author_only"', show_source)
        self.assertIn('acquired.source_ref || acquired.source_url || acquired.url', show_source)
        self.assertNotIn("reference.authors || resolve.matched_authors", show_source)

    def test_uncited_source_use_is_explicit_in_table_and_drawer(self):
        import json

        root = default_asset_root()
        script = (root / "app.js").read_text(encoding="utf-8")
        styles = (root / "app.css").read_text(encoding="utf-8")
        self.assertIn('new Set((state.projection.table_only_citations || []).map(item => item.ref_id))', script)
        self.assertIn('tableOnlySourceIds.has(item.reference.id) ? "table_only" : "uncited"', script)
        self.assertIn('const sourceClaimCount = item => (item.claim_ids || []).length', script)
        self.assertIn('el("span", {}, "0"), badge(sourceUsage(item))', script)
        self.assertIn('label: "column.source_count", value: sourceClaimCount', script)
        self.assertIn('get: sourceUsage, status: true', script)
        self.assertIn('usage === "table_only" ? t("usage.table_only_explanation")', script)
        self.assertIn('t("usage.uncited_explanation")', script)
        self.assertIn('.cv-badge.cv-uncited {', styles)
        self.assertIn('.cv-badge.cv-table_only {', styles)
        for language, text in (
            ("en", "No citation to this bibliography entry was detected"),
            ("it", "Nel manoscritto non è stata rilevata alcuna citazione"),
        ):
            messages = json.loads(
                (root / "locales" / f"{language}.json").read_text(encoding="utf-8")
            )["messages"]
            self.assertIn(text, messages["usage.uncited_explanation"])
            self.assertIn("status.table_only", messages)
            self.assertIn("usage.table_only_explanation", messages)

    def test_html_projection_carries_persisted_bibliographic_integrity(self):
        import json

        projection = _projection()
        source = projection.value["sources"][0]
        source["reference"].update({
            "title": "Cited title", "year": 2020, "ay_surname": "Smith",
        })
        source["resolve"] = {
            "status": "resolved", "via": "crossref_metadata",
            "matched_title": "Matched title",
            "evidence_profile": {"bibliographic_adjudication": {
                "identity_status": "identified_with_errors",
            }},
            "metadata_match": {
                "title_overlap": 0.75, "year_match": False, "matched_year": 2021,
            },
            "bibliographic_integrity": {
                "version": 1,
                "status": "METADATA_DISCREPANCY",
                "source_identity": "identified_with_errors",
                "source_identity_state": "resolved_strong_declared",
                "resolution_basis": "doi",
                "complete": False,
                "fields": {
                    "title": {
                        "cited": "Cited title",
                        "observed": "Matched title",
                        "status": "mismatch",
                        "reason": "title_mismatch",
                        "provenance": {
                            "provider": "crossref_metadata",
                            "record_scheme": "doi",
                            "record_value": "10.1000/work",
                            "metadata_field": "matched_title",
                        },
                    },
                    "year": {
                        "cited": "2024",
                        "observed": None,
                        "status": "unverified",
                        "reason": "selected_metadata_field_missing",
                        "provenance": {
                            "provider": "crossref_metadata",
                            "record_scheme": "doi",
                            "record_value": "10.1000/work",
                            "metadata_field": None,
                        },
                    },
                },
            },
        }

        rendered = render_human_report(projection).body
        payload = rendered.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        data = json.loads(payload)
        exported = data["projection"]["sources"][0]["resolve"]
        self.assertEqual(
            exported["bibliographic_integrity"],
            source["resolve"]["bibliographic_integrity"],
        )
        self.assertEqual(exported["status"], "resolved")
        self.assertEqual(exported["metadata_match"]["matched_year"], 2021)

    def test_overview_accounts_for_related_outcomes(self):
        from core.report.human.assets import default_asset_root

        source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
        outcome_order = (
            'const outcomeKinds = ["supports", "supports_unconfirmed", "partial", "unresolved", '
            '"contradicts", "related", "off_topic"];')

        self.assertEqual(source.count(outcome_order), 1)
        # The bar with its legend, and the metric cards.
        self.assertEqual(source.count("outcomeKinds."), 2)
        self.assertIn('params: {outcome: kind}', source)

    def test_pair_drawer_surfaces_each_rejected_jury2_cycle_with_jury1_outcome(self):
        from core.report.human.assets import default_asset_root

        source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
        show_pair = source.split("const showPair", 1)[1].split("const showClaim", 1)[0]

        self.assertIn("pair.rejected_jury2_attempts || []", show_pair)
        self.assertIn("item.jury1_outcome", show_pair)
        self.assertIn("item.proposal", show_pair)
        self.assertIn("review.event_type", show_pair)
        self.assertIn("review.reason", show_pair)
        self.assertIn('t("heading.jury2_rejected_attempts")', show_pair)
        self.assertLess(
            show_pair.index('t("heading.jury2_rejected_attempts")'),
            show_pair.index("const evidence = evidenceCard"),
        )
        pairs_view = source.split("const pairs =", 1)[1].split("const structured", 1)[0]
        self.assertIn("rejectedJury2Count(item)", pairs_view)
        self.assertIn('t("value.jury2_rejections"', pairs_view)

    def test_guard_terminated_pair_drawer_explains_rejected_proposals(self):
        from core.report.human.assets import default_asset_root

        source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
        show_pair = source.split("const showPair", 1)[1].split("const showClaim", 1)[0]

        self.assertIn('const finalizer = provenance.finalizer || {}, rejections = pair.jury1_rejections || [];', source)
        self.assertIn('const rejectedJury1Attempts = pair.rejected_jury1_attempts || [];', source)
        self.assertIn('const guardTerminated = rejectedJury1Attempts.length > 0', source)
        self.assertNotIn('else if (guardTerminated) drawer.append', show_pair)
        self.assertIn('rejectedJury1Attempts.forEach(item =>', source)
        self.assertIn('["field.rejection_cause", item.cause', source)
        self.assertIn('t("heading.rejected_proposals")', source)
        self.assertEqual(show_pair.count('t("attention.jury1_guard")'), 1)
        self.assertIn('guardTerminated ? "" : t("value.not_recorded")', show_pair)

    def test_offline_mobile_navigation_updates_fragment_and_accessible_state(self):
        import json
        import shutil
        import subprocess

        node = shutil.which("node")
        self.assertIsNotNone(node)
        harness = r"""
const {reportState,runReport} = require("./tests/report/report-browser.cjs");
const data = require("./tests/fixtures/thesis_audit/arxiv_version.json");
const result = runReport(reportState("en",data),"#overview",async () => {
  const menu=document.querySelector(".report-menu");
  const nav=document.getElementById(menu.getAttribute("aria-controls"));
  const initial=menu.getAttribute("aria-expanded");
  menu.click();
  const opened=menu.getAttribute("aria-expanded");
  const openLabel=menu.getAttribute("aria-label");
  const loaded=new Promise(resolve=>window.addEventListener("hashchange",resolve,{once:true}));
  [...nav.querySelectorAll("button")].find(button=>button.textContent.includes("Sources")).click();
  await loaded;
  return {initial,opened,openLabel,route:location.hash,closed:document.querySelector(".report-menu").getAttribute("aria-expanded"),
    selected:document.querySelector("#cv-sidebar [aria-current=page]").textContent};
});
process.stdout.write(JSON.stringify(result));
"""
        completed = subprocess.run(
            [node, "-e", harness], cwd=default_asset_root().parents[3],
            capture_output=True, text=True, check=True, timeout=150,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["initial"], "false")
        self.assertEqual(result["opened"], "true")
        self.assertIn("Close", result["openLabel"])
        self.assertEqual(result["route"], "#sources")
        self.assertEqual(result["closed"], "false")
        self.assertIn("Sources", result["selected"])

    def test_user_source_confirmation_is_rendered_fresh_reused_and_undated_in_both_locales(self):
        import copy
        import json
        import shutil
        import subprocess

        from core.report.user_source_confirmation import apply_user_source_confirmation

        low = {"status": "unverified", "reference_status_tag": "unverified_low_indexability",
               "tag_reason": "weak index"}

        def row(source_id, **extra):
            return {"source_text_id": f"src-{source_id}", "ref_id": source_id, "tier": "fulltext",
                    "supplied_by": "user", "supplied_via": "user_manifest", "sha256": "ab" * 32,
                    "recorded_at": "2026-12-15T10:00:00Z", **extra}

        reused = {"library_reuse": True, "library_checked_at": "2026-12-19T08:00:00+00:00"}
        # 23:30 at UTC-05:00 on the 10th is the 11th in UTC, the date A8 prints.
        resolves = {
            "SRC-FRESH": apply_user_source_confirmation(
                {"SRC-FRESH": low}, [row("SRC-FRESH")], {}, ())["SRC-FRESH"],
            "SRC-REUSED": apply_user_source_confirmation(
                {"SRC-REUSED": low},
                [row("SRC-REUSED", **reused, library_user_supplied_at="2026-12-10T23:30:00-05:00")],
                {}, ())["SRC-REUSED"],
            "SRC-UNDATED": apply_user_source_confirmation(
                {"SRC-UNDATED": low}, [row("SRC-UNDATED", **reused)], {}, ())["SRC-UNDATED"],
        }
        self.assertEqual(resolves["SRC-REUSED"]["user_source_confirmation"]["user_supplied_on"], "2026-12-11")
        self.assertEqual(resolves["SRC-UNDATED"]["reference_status_tag"], "unverified_low_indexability")

        projection = _projection()
        base_source = projection.value["sources"][0]
        sources = []
        for source_id, resolve in resolves.items():
            item = copy.deepcopy(base_source)
            item["reference"] = {"id": source_id, "ref_number": 1, "raw_entry": source_id,
                                 "title": source_id, "doi": "10.1000/example"}
            item["display_id"] = source_id
            item["resolve"] = resolve
            item["claim_ids"] = []
            sources.append(item)
        projection.value["sources"] = sources
        # Listing the sources for review exercises the overview flag as well.
        projection.value["attention"] = [
            {"entity": "source", "ref_id": source_id, "source_display_id": source_id,
             "identity_status": "unverified"} for source_id in resolves
        ]
        payload = render_human_report(projection).body.split(
            '<script id="cv-data" type="application/json">', 1
        )[1].split("</script>", 1)[0]
        data = json.loads(payload)["projection"]

        node = shutil.which("node")
        if node is None:
            self.fail("Node.js is required to exercise the report's actual app.js rendering")
        harness = r"""
const fs = require("node:fs");
const {reportState,runReport} = require("./tests/report/report-browser.cjs");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));
const result = runReport(reportState(payload.locale,payload.data),"#overview",async () => {
  const out = {flags:{}, drawers:{}};
  for (const flag of document.querySelectorAll(".rd-flag")) {
    const row = flag.closest("button");
    out.flags[row.querySelector("strong").textContent.trim()] = flag.textContent.trim();
  }
  out.diag = (document.querySelector("#chapter-overview") || document.body).textContent.slice(0, 500);
  const wait = () => new Promise(resolve => setTimeout(resolve, 50));
  for (const id of ["SRC-FRESH", "SRC-REUSED", "SRC-UNDATED"]) {
    const loaded = new Promise(resolve => window.addEventListener("hashchange", resolve, {once:true}));
    location.hash = "#sources?ref=" + id;
    await loaded;
    await wait();
    document.querySelector(".rd-record").click();
    await wait();
    out.drawers[id] = document.querySelector(".cv-drawer-header").parentElement.textContent;
  }
  return out;
});
process.stdout.write(JSON.stringify(result));
"""
        expected = {
            "en": {
                "fresh": "Identity confirmed by you (source you provided)",
                "reused": "confirmed by user on 2026-12-11, reused from Library",
                "undated": "Not automatically confirmed: low indexability",
            },
            "it": {
                "fresh": "Identità confermata da te (fonte fornita da te)",
                "reused": "confermato dall'utente il 2026-12-11, riutilizzato dalla Libreria",
                "undated": "Non confermata automaticamente: bassa indicizzabilità",
            },
        }
        for locale, labels in expected.items():
            completed = subprocess.run(
                [node, "-e", harness], input=json.dumps({"locale": locale, "data": data}),
                cwd=default_asset_root().parents[3], capture_output=True, text=True,
                encoding="utf-8", check=False, timeout=120,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr[-1500:])
            result = json.loads(completed.stdout)
            self.assertEqual(len(result["flags"]), 3, (locale, result["flags"], result["diag"]))
            self.assertEqual(len(result["drawers"]), 3, (locale, list(result["drawers"])))
            for place in ("flags", "drawers"):
                shown = result[place]
                # Overview flags are exact; drawers carry the label among other text.
                check = (lambda text, want: text == want) if place == "flags" else (lambda text, want: want in text)
                self.assertTrue(check(shown["SRC-FRESH"], labels["fresh"]), (locale, place, shown["SRC-FRESH"][:200]))
                self.assertTrue(check(shown["SRC-REUSED"], labels["reused"]), (locale, place, shown["SRC-REUSED"][:200]))
                self.assertTrue(check(shown["SRC-UNDATED"], labels["undated"]), (locale, place, shown["SRC-UNDATED"][:200]))
                # A reused row never shows the bare label, and the other rows never show the reuse one.
                self.assertNotIn(labels["fresh"], shown["SRC-REUSED"])
                self.assertNotIn(labels["reused"], shown["SRC-FRESH"])
                self.assertNotIn(labels["reused"], shown["SRC-UNDATED"])
                self.assertNotIn(labels["fresh"], shown["SRC-UNDATED"])
