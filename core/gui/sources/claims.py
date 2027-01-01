"""Sources claim result rendering, selection and disclosure for the desktop window.

The controller owns no state: every attribute, widget and window method stays on
the desktop window and is reached through ``window``.  Qt is bound lazily so this
module imports without PySide6.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from html import escape

from core.gui.sources.outcomes import is_overclaim
from core.gui.sources.summary_html import _jury1_diagnostics_html
from core.gui.sources.summary_sections import _looked_for_text, _not_started_label


@lru_cache(maxsize=None)
def _sourcesclaimscontroller_class(QtCore, QtWidgets):
    class SourcesClaimsController:
        def __init__(self, window, *, text):
            self.window = window
            self.text = text

        def _claim_operational_label(self, pair):
            text = self.text
            status = pair.get("status")
            if status is None:
                return _not_started_label(pair, text, _looked_for_text(self.window))
            if status == "open":
                return text["claim_status_running"] if pair.get("in_progress") else text["claim_status_waiting"]
            if pair.get("accepted_despite_refusal") is True:
                return text["claim_status_accepted"]
            return text.get(
                f"claim_status_{status}",
                str(status).replace("_", " ").capitalize(),
            )

        def _claim_outcome_label(self, pair):
            text = self.text
            record = pair.get("jury1_record")
            outcome = pair.get("jury1_outcome") or (
                record.get("outcome") if isinstance(record, Mapping) else None
            )
            label = (
                text["claim_outcome_overclaim"] if is_overclaim(outcome, record)
                else text.get(f"atlas_outcome_{outcome}", str(outcome))
                if isinstance(outcome, str) else text["claim_no_semantic_result"]
            )
            jury2 = pair.get("jury2_record")
            if isinstance(jury2, Mapping) and jury2.get("result") in ("unchecked", "uncertain"):
                return text["claim_unconfirmed_outcome"].format(outcome=label)
            return label

        def _render_claim_results(self, *_args):
            window = self.window
            text = self.text
            if not hasattr(window, "claim_tree"):
                return
            selected_item = window.claim_tree.currentItem()
            selected_payload = (
                selected_item.data(0, QtCore.Qt.ItemDataRole.UserRole)
                if selected_item is not None else None
            )
            selected_key = None
            if isinstance(selected_payload, Mapping):
                pair = selected_payload.get("pair") or {}
                selected_key = (
                    selected_payload.get("kind"), selected_payload.get("claim_id"),
                    pair.get("ref_id"), pair.get("scope"),
                )
            query = window.claim_search.text().casefold().strip()
            window.claim_tree.blockSignals(True)
            window.claim_tree.clear()
            restore = None
            for index, claim_item in enumerate(window._claim_results, start=1):
                claim = claim_item.get("claim")
                if not isinstance(claim, Mapping):
                    continue
                claim_id = str(claim.get("id") or "")
                sentence = str(claim.get("sentence") or "")
                display_id = f"C{claim.get('claim_order') or index}"
                pairs = [
                    pair for pair in claim_item.get("pair_results", ())
                    if isinstance(pair, Mapping)
                ]
                unresolved = [
                    row for row in claim_item.get("source_correction_unresolved", ())
                    if isinstance(row, Mapping)
                ]
                query_text = " ".join((
                    sentence,
                    *(str(value) for pair in pairs for value in (
                        pair.get("source_title"), pair.get("ref_id"), pair.get("scope"),
                        pair.get("jury1_outcome"), pair.get("status"),
                    ) if value is not None),
                    *(str(value) for row in unresolved for value in (
                        row.get("marker_raw"), row.get("status"),
                        *(row.get("candidate_ref_ids") or ()),
                    ) if value is not None),
                )).casefold()
                if query and query not in query_text:
                    continue
                root = QtWidgets.QTreeWidgetItem((
                    f"{display_id} · {sentence or text['claim_text_not_recorded']}", "",
                    text["claim_source_correction_warning"].format(count=len(unresolved))
                    if unresolved else "",
                ))
                root.setToolTip(0, sentence or text["claim_text_not_recorded"])
                root.setData(0, QtCore.Qt.ItemDataRole.UserRole, {
                    "kind": "claim", "claim_id": claim_id, "claim": claim,
                    "claim_item": claim_item,
                })
                window.claim_tree.addTopLevelItem(root)
                if selected_key == ("claim", claim_id, None, None):
                    restore = root
                for pair in pairs:
                    result_label = window._claim_outcome_label(pair)
                    operational_label = window._claim_operational_label(pair)
                    scope = pair.get("scope")
                    scope_label = (
                        text.get(f"verification_scope_{scope}", str(scope).replace("_", " "))
                        if isinstance(scope, str) and scope
                        else text["claim_scope_not_recorded"]
                    )
                    source_title = str(
                        pair.get("source_title") or pair.get("ref_id") or text["unavailable"]
                    )
                    child = QtWidgets.QTreeWidgetItem((
                        f"{source_title} · {scope_label}", result_label, operational_label,
                    ))
                    child.setToolTip(0, f"{source_title} · {scope_label}")
                    child.setToolTip(1, (
                        f"{result_label}\n{text['claim_outcome_overclaim_hint']}"
                        if is_overclaim(pair.get("jury1_outcome"), pair.get("jury1_record"))
                        else result_label
                    ))
                    child.setToolTip(2, operational_label)
                    child.setData(0, QtCore.Qt.ItemDataRole.UserRole, {
                        "kind": "pair", "claim_id": claim_id, "claim": claim,
                        "claim_item": claim_item, "pair": pair,
                    })
                    root.addChild(child)
                    if selected_key == ("pair", claim_id, pair.get("ref_id"), scope):
                        restore = child
                root.setExpanded(True)
            window.claim_tree.blockSignals(False)
            if restore is not None:
                window.claim_tree.setCurrentItem(restore)
            elif window.claim_tree.topLevelItemCount():
                window.claim_tree.setCurrentItem(window.claim_tree.topLevelItem(0))
            else:
                window.claim_detail_view.clear()
                window.claim_source_button.hide()
                if query:
                    window.claim_results_note.setText(text["claim_search_no_results"])
                elif not window._claim_results:
                    window.claim_results_note.setText(text["claim_no_results"])

        def _show_claim_result_selection(self):
            window = self.window
            text = self.text
            item = window.claim_tree.currentItem()
            payload = item.data(0, QtCore.Qt.ItemDataRole.UserRole) if item else None
            for name in ("explanation", "evidence"):
                button = getattr(window, f"claim_{name}_button")
                button.blockSignals(True)
                button.setChecked(False)
                button.blockSignals(False)
                button.setText(text[f"claim_expand_{name}"])
                getattr(window, f"claim_{name}_view").hide()
            if not isinstance(payload, Mapping):
                window.claim_detail_view.clear()
                window.claim_source_button.hide()
                window.claim_explanation_button.hide()
                window.claim_evidence_button.hide()
                return
            claim = payload.get("claim")
            claim = claim if isinstance(claim, Mapping) else {}
            claim_text = str(claim.get("sentence") or text["claim_text_not_recorded"])
            claim_id = str(claim.get("id") or "")
            if payload.get("kind") != "pair":
                citations = payload.get("claim_item", {}).get("citations") or ()
                unresolved = [
                    row for row in payload.get("claim_item", {}).get(
                        "source_correction_unresolved", (),
                    ) if isinstance(row, Mapping)
                ]
                rows = "".join(
                    f"<li>{escape(str(citation.get('marker_raw') or citation.get('ref_id') or text['unavailable']))}</li>"
                    for citation in citations if isinstance(citation, Mapping)
                )
                unresolved_rows = "".join(
                    "<li>"
                    f"<strong>{escape(str(row.get('marker_raw') or text['unavailable']))}</strong> · "
                    f"{escape(text.get('claim_source_correction_status_' + str(row.get('status')), str(row.get('status') or text['unavailable'])))}"
                    f"<br>{escape(text['claim_source_correction_candidates'])}: "
                    f"{escape(', '.join(str(ref_id) for ref_id in row.get('candidate_ref_ids', ()) if isinstance(ref_id, str)))}"
                    "</li>"
                    for row in unresolved
                )
                linked_source = any(
                    isinstance(citation, Mapping)
                    and isinstance(citation.get("ref_id"), str)
                    and citation.get("ref_id")
                    for citation in citations
                )
                html = (
                    f"<h2>{escape(text['claim_title'].format(number=claim.get('claim_order') or ''))}</h2>"
                    f"<p>{escape(claim_text).replace(chr(10), '<br>')}</p>"
                )
                if rows:
                    html += (
                        f"<h3>{escape(text['claim_citations'])}</h3>"
                        f"<ul>{rows}</ul>"
                    )
                if unresolved_rows:
                    html += (
                        f"<h3>{escape(text['claim_source_correction_unresolved'])}</h3>"
                        f"<ul>{unresolved_rows}</ul>"
                    )
                if not linked_source and not unresolved_rows:
                    html += f"<p>{escape(text['claim_no_citations'])}</p>"
                window.claim_detail_view.setHtml(html)
                window.claim_source_button.hide()
                window.claim_explanation_button.hide()
                window.claim_evidence_button.hide()
                return

            pair = payload.get("pair")
            pair = pair if isinstance(pair, Mapping) else {}
            record = pair.get("jury1_record")
            record = record if isinstance(record, Mapping) else {}
            outcome = pair.get("jury1_outcome") or record.get("outcome")
            source_title = str(pair.get("source_title") or pair.get("ref_id") or text["unavailable"])
            scope = pair.get("scope")
            scope_label = (
                text.get(f"verification_scope_{scope}", str(scope).replace("_", " "))
                if isinstance(scope, str) and scope else text["claim_scope_not_recorded"]
            )

            def paragraph(label, value):
                if value is None or value == "":
                    return ""
                body = escape(str(value)).replace("\n", "<br>")
                return f"<p><strong>{escape(label)}</strong><br>{body}</p>"

            availability = pair.get("current_text_availability")
            availability_label = text.get(
                f"claim_text_{availability}",
                str(availability).replace("_", " ") if availability else text["unavailable"],
            )
            basis = pair.get("verification_basis")
            basis_label = text.get(
                f"claim_basis_{basis}",
                str(basis).replace("_", " ") if basis else text["unavailable"],
            )
            status_label = window._claim_operational_label(pair)
            result_label = window._claim_outcome_label(pair)
            diagnostics = _jury1_diagnostics_html(
                {**record, "outcome": outcome}, text, dark=window._dark,
            )
            sections = [
                f"<h2>{escape(text['claim_pair_title'].format(source=source_title, scope=scope_label))}</h2>",
                f"<p>{escape(text['claim_semantic_outcome'])}: {escape(result_label)}"
                + (f" {diagnostics.role_badge}" if diagnostics.role_badge else "") + "</p>",
                f"<p>{escape(text['claim_verification_status'])}: {escape(status_label)}</p>",
                f"<p>{escape(text['claim_current_text'])}: {escape(availability_label)}</p>",
                f"<p>{escape(text['claim_verification_basis'])}: {escape(basis_label)}</p>",
            ]
            if pair.get("terminal_cause"):
                cause = str(pair["terminal_cause"]).replace("_", " ")
                sections.append(paragraph(text["claim_operational_cause"], cause))
            jury2 = pair.get("jury2_record")
            if isinstance(jury2, Mapping):
                jury2_result = {
                    "accepted": text["summary_jury2_accepted"],
                    "rejected": text.get("summary_jury2_rejected", text["summary_jury2_pending"]),
                    "not_evaluated": text.get("summary_jury2_not_evaluated", text["summary_jury2_pending"]),
                    "unchecked": text["summary_jury2_unchecked"],
                    "uncertain": text["summary_jury2_uncertain"],
                    "pending": text["summary_jury2_pending"],
                }.get(str(jury2.get("result") or "pending"), text["summary_jury2_pending"])
                sections.append(paragraph(text["claim_jury2_result"], jury2_result))
                sections.append(paragraph(text["claim_jury2_reason"], jury2.get("reason")))
            if outcome in {"supports", "partial"}:
                sections.append(paragraph(text["claim_supported_content"], record.get("supported_content")))
            if outcome == "partial":
                unsupported = paragraph(text["claim_unsupported_content"], record.get("unsupported_content"))
                if diagnostics.gap_badges:
                    unsupported = (
                        unsupported.replace("<br>", f"<br>{diagnostics.gap_badges}<br>", 1)
                        if unsupported else
                        f"<p><strong>{escape(text['claim_unsupported_content'])}</strong><br>"
                        f"{diagnostics.gap_badges}</p>"
                    )
                sections.append(unsupported)
            if outcome == "contradicts":
                sections.append(paragraph(text["claim_incompatible_proposition"], record.get("incompatible_proposition")))
            if outcome == "non_decidable":
                sections.append(paragraph(text["claim_non_decidable_reason"], record.get("non_decidable_reason")))
            sections.append(diagnostics.note)
            sections.append(paragraph(text["claim_narrative_reason"], record.get("narrative_reason")))
            explanation = record.get("explanation")
            if explanation:
                window.claim_explanation_view.setPlainText(str(explanation))
                window.claim_explanation_button.show()
            else:
                window.claim_explanation_view.clear()
                window.claim_explanation_button.hide()
            evidence = record.get("evidence") or ()
            if evidence:
                evidence_rows = []
                for entry in evidence:
                    if not isinstance(entry, Mapping):
                        continue
                    quote = entry.get("quotation")
                    source_text = entry.get("source_text")
                    contents = paragraph(text["claim_evidence_quote"], quote)
                    if source_text and source_text != quote:
                        contents += paragraph(text["claim_evidence_source_text"], source_text)
                    if contents:
                        evidence_rows.append(f"<li>{contents}</li>")
                if evidence_rows:
                    window.claim_evidence_view.setHtml(f"<ul>{''.join(evidence_rows)}</ul>")
                    window.claim_evidence_button.show()
                else:
                    window.claim_evidence_view.clear()
                    window.claim_evidence_button.hide()
            else:
                window.claim_evidence_view.clear()
                window.claim_evidence_button.hide()
            if not any(record.get(key) for key in (
                "supported_content", "unsupported_content", "incompatible_proposition",
                "narrative_reason", "non_decidable_reason", "explanation",
            )) and outcome is not None:
                sections.append(f"<p>{escape(text['claim_narrative_unavailable'])}</p>")
            window.claim_detail_view.setHtml("".join(sections))
            window._claim_source_ref_id = str(pair.get("ref_id") or "") or None
            window.claim_source_button.setVisible(window._claim_source_ref_id is not None)

        def _set_claim_disclosure(self, kind: str, visible: bool):
            window = self.window
            text = self.text
            if kind not in {"explanation", "evidence"}:
                return
            button = getattr(window, f"claim_{kind}_button")
            view = getattr(window, f"claim_{kind}_view")
            view.setVisible(bool(visible))
            button.setText(text[
                f"claim_collapse_{kind}" if visible else f"claim_expand_{kind}"
            ])
            if visible:
                view.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

        def _open_claim_source(self):
            window = self.window
            if window._claim_source_ref_id is None:
                return
            window.analysis_results_pages.setCurrentIndex(0)
            window.source_filter.setCurrentIndex(0)
            window.source_phase_filter.setCurrentIndex(0)
            window.source_search.setText(window._claim_source_ref_id)

    return SourcesClaimsController


def build_sources_claims_controller(window, QtCore, QtWidgets, **dependencies):
    return _sourcesclaimscontroller_class(QtCore, QtWidgets)(window, **dependencies)
