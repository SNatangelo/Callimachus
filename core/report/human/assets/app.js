// core/report/human/assets/app.js
// Copyright (C) 2026 Stefano Natangelo
// SPDX-License-Identifier: AGPL-3.0-only
(() => {
  "use strict";
  const state = JSON.parse(document.getElementById("cv-data").textContent);
  const app = document.getElementById("cv-app");
  const secondhand = state.projection.secondhand || [], notSearched = state.projection.secondhand_not_performed || [];
  const viewNames = ["overview", "claims", "sources", "pairs", ...(secondhand.length || notSearched.length ? ["secondhand"] : []), "method", "diagnostics", "provenance"];
  const readRoute = () => {
    const fragment = location.hash.slice(1);
    const separator = fragment.indexOf("?");
    return {
      view: (separator >= 0 ? fragment.slice(0, separator) : fragment) || "overview",
      params: new URLSearchParams(separator >= 0 ? fragment.slice(separator + 1) : ""),
    };
  };
  let active = readRoute().view;
  let localeId = state.initial_locale;
  let themeId = state.initial_theme;
  let opener;

  const el = (tag, attrs = {}, text) => {
    const node = document.createElement(tag);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== false) node.setAttribute(key, String(value));
    });
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };
  const add = (node, ...items) => {
    items.flat().filter(Boolean).forEach(item => node.append(item));
    return node;
  };
  const textNode = value => el("bdi", {dir: "auto"}, value || "");
  const loc = () => state.catalog.locales[localeId];
  const t = (key, values = {}) => {
    const value = loc().messages[key];
    if (typeof value !== "string") throw new Error("invalid localized message");
    return value.replace(/\{([a-z][a-z0-9_]*)\}/g, (_, name) => String(values[name] ?? ""));
  };
  const code = value => String(value || "").toLowerCase().replace(/[^a-z0-9_.-]+/g, "-");
  const status = value => {
    if (value === null || value === undefined || value === "") return t("value.not_recorded");
    const key = `status.${code(value)}`;
    return typeof loc().messages[key] === "string"
      ? t(key)
      : t("status.unknown", {value: String(value).replaceAll("_", " ")});
  };
  // Mirrors accepted_despite_refusal: Low and Medium accept a support or a partial support whose passages Jury 2 refused.
  const acceptedDespiteRefusal = pair => (pair.verification || {}).assurance === "contested"
    && ["supports", "partial"].includes((pair.verification || {}).semantic_outcome);
  // Mirrors is_unconfirmed: a recorded verdict that is only a proposal.
  const unconfirmedVerdict = pair => ["contested", "pertinence_unchecked", "pertinence_uncertain"].includes((pair.verification || {}).assurance)
    && !acceptedDespiteRefusal(pair);
  // Verify opens no pair for a source without text: that pair cannot start, it is not merely waiting.
  const shownStatus = pair => pair.operational_status === "not_started" && pair.missing_verdict === "source_text_unavailable"
    ? "source_text_unavailable" : acceptedDespiteRefusal(pair) ? "accepted" : pair.operational_status;
  const openProposal = pair => shownStatus(pair) === "uncertain" || unconfirmedVerdict(pair);
  // A confirmation carried over from the Library names the day the user supplied the document.
  const tagStatus = resolve => {
    const proof = (resolve || {}).user_source_confirmation;
    if (resolve.reference_status_tag === "confirmed_by_user_source" && proof && proof.reused_from_library === true) {
      if (typeof proof.user_supplied_on !== "string" || !proof.user_supplied_on) throw new Error("reused confirmation without a date");
      return t("status.confirmed_by_user_source_reused", {date: proof.user_supplied_on});
    }
    return status(resolve.reference_status_tag);
  };
  const integrityReason = reason => {
    const key = typeof reason === "string" ? `integrity.reason.${reason}` : "";
    return key && typeof loc().messages[key] === "string" ? t(key) : reason;
  };
  const classFor = value => `cv-${code(value || "neutral")}`;
  const badge = value => semanticBadge(value);
  const card = (...items) => add(el("section", {class: "cv-card"}), items);
  const section = (titleKey, ...items) => add(el("section", {class: "cv-section"}), el("h2", {class: "cv-section-title"}, t(titleKey)), items);
  const countedSection = (titleKey, count, ...items) => add(el("section", {class: "cv-section"}), add(el("div", {class: "cv-section-heading"}), el("h2", {class: "cv-section-title"}, t(titleKey)), el("span", {class: "cv-section-count"}, t("attention.items_count", {count}))), items);
  const quote = value => el("blockquote", {class: "cv-quote"}, value || t("value.not_recorded"));
  const query = () => readRoute().params;
  const routeHash = (view, params) => {
    const serialized = params.toString();
    return `#${view}${serialized ? `?${serialized}` : ""}`;
  };
  const setRoute = (view, params) => {
    const nextHash = routeHash(view, params);
    active = view;
    if (location.hash === nextHash) render(); else location.hash = nextHash;
  };
  const setQuery = (name, value) => {
    const next = query();
    if (value) next.set(name, value); else next.delete(name);
    setRoute(active, next);
  };
  const navigate = (view, params = {}) => {
    const next = new URLSearchParams();
    Object.entries(params).forEach(([name, value]) => {
      if (value !== null && value !== undefined && value !== "") next.set(name, String(value));
    });
    setRoute(view, next);
    requestAnimationFrame(() => window.scrollTo({top: 0}));
  };
  const outcome = pair => (pair.verification || {}).semantic_outcome || ((pair.verification || {}).result_class === "unresolved" ? "unresolved" : "no_outcome");
  // A support nobody confirmed credits nothing: it is counted and listed apart from the full supports.
  const countedOutcome = pair => outcome(pair) === "supports" && unconfirmedVerdict(pair) ? "supports_unconfirmed" : outcome(pair);
  const outcomeKinds = ["supports", "supports_unconfirmed", "partial", "unresolved", "contradicts", "related", "off_topic"];
  // An overclaim is recorded, counted and coloured as partial; only its name differs.
  const outcomeKey = (pair, value) => value === "partial" && pair?.decision?.overclaim === true ? "overclaim" : value;
  const outcomeBadge = (pair, value) => {
    // A support that is only a proposal never wears the green of a confirmed one.
    const open = value === "supports" && pair && unconfirmedVerdict(pair) ? "supports_unconfirmed" : null;
    const key = open || outcomeKey(pair, value), tag = semanticBadge(open || value, key);
    if (key === "overclaim") tag.title = t("pair.overclaim_hint");
    return tag;
  };
  const pairMap = key => {
    const map = new Map();
    (state.projection.pairs || []).forEach(pair => {
      if (!map.has(pair[key])) map.set(pair[key], []);
      map.get(pair[key]).push(pair);
    });
    return map;
  };
  const byClaim = pairMap("claim_id");
  const bySource = pairMap("ref_id");
  const claimById = new Map((state.projection.claims || []).map(item => [item.claim.id, item]));
  const sourceById = new Map((state.projection.sources || []).map(item => [item.reference.id, item]));
  const tableOnlySourceIds = new Set((state.projection.table_only_citations || []).map(item => item.ref_id));
  const sourceUsage = item => (item.claim_ids || []).length
    ? "cited" : tableOnlySourceIds.has(item.reference.id) ? "table_only" : "uncited";
  const unrelatedPassages = review => ((review && review.passages) || []).filter(item => !item.fits_claim).map(item => item.id).join(", ");
  // A Jury1 cycle can be answered by several models, one question each.
  const modelNames = step => step ? (step.cycle_models || [step]).map(model => [model.provider_id, model.model_id].filter(Boolean).join(" / ")).filter(Boolean) : [];
  const modelText = step => modelNames(step).join(", ");
  const modelsFor = pairs => [...new Set(pairs.flatMap(pair => {
    const provenance = pair.verdict_provenance || {};
    return [provenance.proposal, ...(provenance.jury2_reviews || [])].flatMap(modelNames);
  }))].join("; ") || t("value.not_recorded");
  const rejectedJury2Count = pair => (pair.rejected_jury2_attempts || []).length;
  const detailList = entries => {
    const list = el("dl", {class: "cv-detail-list"});
    entries.filter(([, value]) => value !== null && value !== undefined && value !== "" && (!Array.isArray(value) || value.length)).forEach(([key, value]) => {
      const dd = el("dd");
      if (Array.isArray(value)) {
        const ul = el("ul", {class: "cv-detail-items"});
        value.filter(Boolean).forEach(item => ul.append(add(el("li"), item instanceof Node ? item : textNode(item))));
        dd.append(ul);
      } else dd.append(value instanceof Node ? value : textNode(value));
      list.append(el("dt", {}, t(key)), dd);
    });
    return list;
  };
  const detailCard = (titleKey, entries) => card(el("h3", {class: "cv-section-title"}, t(titleKey)), detailList(entries));
  const orphanCard = (citations, hasLinkedPairs) => {
    const list = el("ul", {class: "cv-orphan-citation-list"});
    citations.forEach(citation => list.append(add(
      el("li", {class: "cv-orphan-citation"}),
      el("strong", {}, orphanCitationLabel(citation)),
      el("span", {class: "cv-orphan-marker"}, t("attention.orphan_marker_copy", {marker: citationMarker(citation)})),
    )));
    return add(
      el("section", {class: "cv-card cv-orphan-card"}),
      el("h3", {class: "cv-section-title"}, t("heading.orphan_citations")),
      list,
      hasLinkedPairs ? el("p", {class: "cv-orphan-verdict-scope"}, t("attention.orphan_verdict_scope")) : null,
    );
  };
  const ambiguousCard = (citations, hasLinkedPairs) => {
    const list = el("ul", {class: "cv-orphan-citation-list"});
    citations.forEach(citation => list.append(add(
      el("li", {class: "cv-orphan-citation"}),
      el("strong", {}, citationMarker(citation)),
      el("span", {class: "cv-orphan-marker"}, t("attention.ambiguous_copy", {citation: citationMarker(citation)})),
    )));
    return add(el("section", {class: "cv-card cv-orphan-card"}),
      el("h3", {class: "cv-section-title"}, t("heading.ambiguous_citations")), list,
      hasLinkedPairs ? el("p", {class: "cv-orphan-verdict-scope"}, t("attention.orphan_verdict_scope")) : null);
  };
  const audit = record => {
    const details = el("details", {class: "cv-audit"});
    details.append(el("summary", {}, t("heading.audit")), el("pre", {}, JSON.stringify(record, null, 2)));
    return details;
  };
  const timeline = (entries, formatter, emptyText = t("value.not_recorded")) => {
    if (!entries.length) return textNode(emptyText);
    const list = el("div", {class: "cv-timeline"});
    entries.forEach(entry => {
      const content = formatter(entry);
      list.append(add(el("div", {class: "cv-timeline-item"}), el("strong", {}, content.title), el("span", {}, content.detail)));
    });
    return list;
  };
  const backdrop = el("div", {class: "cv-backdrop", hidden: ""});
  const drawer = el("aside", {class: "cv-drawer", hidden: "", role: "dialog", "aria-modal": "true", "aria-labelledby": "cv-drawer-title"});
  const drawerResize = el("div", {class: "cv-drawer-resize", role: "separator", "aria-orientation": "vertical", "aria-label": t("a11y.resize_details"), tabindex: "0"});
  const drawerMinWidth = 360;
  const drawerDefaultMaxWidth = 640;
  const drawerMaxWidth = 960;
  const drawerMobileWidth = 760;
  let preferredDrawerWidth = null;
  let activeDrawerResize = null;
  const drawerViewportWidth = () => Math.max(1, document.documentElement.clientWidth || window.innerWidth);
  const setDrawerWidth = (requestedWidth, remember = false) => {
    const available = drawerViewportWidth();
    const compact = available <= drawerMobileWidth;
    const minimum = Math.min(drawerMinWidth, available);
    const maximum = compact ? available : Math.min(drawerMaxWidth, Math.max(minimum, available - 48));
    const defaultWidth = Math.max(minimum, Math.min(drawerDefaultMaxWidth, Math.round(available * .4)));
    const requested = requestedWidth ?? preferredDrawerWidth ?? defaultWidth;
    const width = compact ? available : Math.round(Math.max(minimum, Math.min(maximum, requested)));
    drawer.style.setProperty("--cv-drawer-width", `${width}px`);
    drawerResize.hidden = compact;
    drawerResize.setAttribute("aria-valuemin", String(minimum));
    drawerResize.setAttribute("aria-valuemax", String(maximum));
    drawerResize.setAttribute("aria-valuenow", String(width));
    if (remember && !compact) preferredDrawerWidth = width;
  };
  const finishDrawerResize = () => {
    if (!activeDrawerResize) return;
    const {pointerId, cursor, userSelect} = activeDrawerResize;
    activeDrawerResize = null;
    document.body.style.cursor = cursor;
    document.body.style.userSelect = userSelect;
    if (drawerResize.hasPointerCapture(pointerId)) drawerResize.releasePointerCapture(pointerId);
  };
  drawerResize.addEventListener("pointerdown", event => {
    if (event.button !== 0 || drawerResize.hidden) return;
    event.preventDefault();
    activeDrawerResize = {pointerId: event.pointerId, x: event.clientX, width: drawer.getBoundingClientRect().width,
      cursor: document.body.style.cursor, userSelect: document.body.style.userSelect};
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    drawerResize.setPointerCapture(event.pointerId);
  });
  document.addEventListener("pointermove", event => {
    if (!activeDrawerResize || event.pointerId !== activeDrawerResize.pointerId) return;
    event.preventDefault();
    setDrawerWidth(activeDrawerResize.width + activeDrawerResize.x - event.clientX, true);
  }, {passive: false});
  const endDrawerResize = event => { if (activeDrawerResize && event.pointerId === activeDrawerResize.pointerId) finishDrawerResize(); };
  document.addEventListener("pointerup", endDrawerResize);
  document.addEventListener("pointercancel", endDrawerResize);
  drawerResize.addEventListener("lostpointercapture", finishDrawerResize);
  window.addEventListener("blur", finishDrawerResize);
  document.addEventListener("visibilitychange", () => { if (document.hidden) finishDrawerResize(); });
  drawerResize.addEventListener("keydown", event => {
    const current = drawer.getBoundingClientRect().width;
    const next = event.key === "ArrowLeft" ? current + 24
      : event.key === "ArrowRight" ? current - 24
      : event.key === "Home" ? drawerMinWidth
      : event.key === "End" ? drawerMaxWidth : null;
    if (next === null) return;
    event.preventDefault();
    setDrawerWidth(next, true);
  });
  window.addEventListener("resize", () => { if (!drawer.hidden) setDrawerWidth(); });
  const close = (clearRoute = true) => {
    finishDrawerResize();
    drawer.hidden = true; backdrop.hidden = true; drawer.replaceChildren();
    document.body.style.overflow = "";
    if (opener?.isConnected) opener.focus();
    if (clearRoute && drawer.dataset.fromRoute) {
      const {view,params} = readRoute();
      if (view === "pairs") {
        params.delete("claim"); params.delete("ref"); params.delete("scope");
        history.replaceState(null, "", routeHash(view,params));
      }
    }
    delete drawer.dataset.fromRoute;
  };
  backdrop.addEventListener("click", close);
  const startDrawer = (title, source) => {
    drawerResize.setAttribute("aria-label", t("a11y.resize_details"));
    if (!drawer.contains(source)) opener = source;
    drawer.scrollTop = 0; drawer.hidden = false; backdrop.hidden = false; drawer.replaceChildren();
    setDrawerWidth();
    document.body.style.overflow = "hidden";
    const button = el("button", {type: "button", "aria-label": t("a11y.close_details")}, t("action.close"));
    button.title = t("action.close");
    button.replaceChildren(reportGlyph(["close","text"]));
    button.addEventListener("click", close);
    drawer.append(drawerResize, add(el("div", {class: "cv-drawer-header"}), el("h2", {id: "cv-drawer-title"}, title), button));
    return button;
  };
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !drawer.hidden) close(); });
  const excerpt = value => {
    const text = String(value || "").trim();
    return text.length > 160 ? `${text.slice(0, 157)}…` : text;
  };
  const claimText = item => item && (item.focus_text || (item.claim || {}).sentence) || t("value.not_recorded");
  const isOrphanCitation = citation => citation && citation.ref_id == null && !(citation.candidate_ref_ids || []).length;
  const orphanCitations = item => (item.citations || []).filter(isOrphanCitation);
  const ambiguousCitations = item => (item.citations || []).filter(citation => citation && citation.ref_id == null && (citation.candidate_ref_ids || []).length);
  const citationMarker = citation => String((citation || {}).marker_raw || "").trim() || t("value.not_recorded");
  const orphanCitationLabel = citation => {
    const item = citation || {}, surname = String(item.surname || "").trim(), year = String(item.year || "").trim();
    return surname && year ? `${surname[0].toLocaleUpperCase()}${surname.slice(1)} · ${year}` : citationMarker(item);
  };
  const sourceCitation = item => item && (item.display_citation || (item.reference || {}).title || (item.reference || {}).raw_entry) || t("value.not_recorded");
  const sourceTitle = item => item && ((item.reference || {}).title || (item.reference || {}).raw_entry || item.display_citation) || t("value.not_recorded");
  const sourceLabel = item => item ? `${item.display_id || ""} ${sourceCitation(item)}`.trim() : t("value.not_recorded");
  const evidenceText = evidence => typeof evidence === "string" ? evidence : (evidence && [evidence.quote, evidence.text, evidence.snippet, evidence.excerpt, evidence.content].find(Boolean)) || "";
  const pairHeading = pair => `${excerpt(claimText(claimById.get(pair.claim_id)))} · ${sourceCitation(sourceById.get(pair.ref_id))} · ${status(pair.scope)}`;
  const reasonBlock = (labelKey, value, tone) => value ? add(
    el("section", {class: `cv-reason-block ${classFor(tone)}`}),
    el("h4", {}, t(labelKey)),
    el("p", {}, value),
  ) : null;
  const attributedVerdict = (value, attribution) => add(
    el("span", {class: "cv-verdict-attribution"}),
    badge(value),
    (typeof attribution === "string" ? attribution : modelText(attribution))
      ? el("span", {}, typeof attribution === "string" ? attribution : modelText(attribution))
      : null,
  );
  const evidenceCard = (pair, decision, verification) => {
    const result = outcome(pair);
    const explicitText = [decision.supported_content, decision.unsupported_content,
      decision.incompatible_proposition, decision.narrative_reason,
      decision.non_decidable_reason].some(value => typeof value === "string" && value.trim());
    const explanation = decision.explanation;
    const blocks = [
      reasonBlock("field.supported_content", ["supports", "partial"].includes(result) ? decision.supported_content : null, result),
      reasonBlock("field.unsupported_content", result === "partial" ? decision.unsupported_content : null, "partial"),
      reasonBlock("field.incompatible_proposition", result === "contradicts" ? decision.incompatible_proposition : null, "contradicts"),
      reasonBlock("field.reason", decision.narrative_reason, result),
      reasonBlock("field.non_decidable_reason", result === "non_decidable" && decision.non_decidable_reason ? status(decision.non_decidable_reason) : null, result),
    ].filter(Boolean);
    if (explanation && !explicitText) {
      blocks.push(reasonBlock("field.explanation", explanation, result));
    } else if (explanation) {
      const recorded = el("details", {class: "cv-recorded-explanation"});
      recorded.append(el("summary", {}, t("field.recorded_explanation")), el("p", {}, explanation));
      blocks.push(recorded);
    }
    if (!blocks.length && result !== "no_outcome") {
      blocks.push(reasonBlock("field.explanation", t("value.narrative_unavailable"), result));
    }
    const decisionEvidence = Array.isArray(decision.evidence) ? decision.evidence : [];
    const verificationEvidence = Array.isArray(verification.evidence) ? verification.evidence : [];
    const excerpts = (decisionEvidence.length ? decisionEvidence : verificationEvidence).map(evidenceText).filter(Boolean);
    if (!blocks.length && !excerpts.length) return null;
    const heading = add(el("div", {class: "cv-evidence-heading"}), el("h3", {class: "cv-section-title"}, t("heading.evidence")), outcomeBadge(pair, result));
    const body = add(el("div", {class: "cv-reason-grid"}), blocks);
    const excerptSection = excerpts.length ? add(
      el("section", {class: `cv-evidence-excerpts ${classFor(result)}`}),
      el("h4", {}, t("field.evidence_excerpts")),
      add(el("div", {class: "cv-evidence-quote-list"}), excerpts.map(value => quote(value))),
    ) : null;
    return add(el("section", {class: `cv-card cv-verdict-card ${classFor(result)}`}), heading, body, excerptSection);
  };

  const showPair = (pair, source) => {
    const closeButton = startDrawer(pairHeading(pair), source);
    const verification = pair.verification || {}, decision = pair.decision || {}, provenance = pair.verdict_provenance || {};
    const finalizer = provenance.finalizer || {}, rejections = pair.jury1_rejections || [];
    const rejectedJury1Attempts = pair.rejected_jury1_attempts || [];
    const guardTerminated = rejectedJury1Attempts.length > 0 || rejections.length > 0 || (pair.pair_state || {}).terminal_cause === "jury1_guard" || finalizer.terminal_cause === "jury1_guard" || finalizer.cause === "jury1_guard";
    drawer.append(detailCard("heading.pair_result", [
      ["field.semantic_outcome", status(outcomeKey(pair, outcome(pair)))], ["field.assurance", status(verification.assurance || verification.resolution)],
      ["field.reason", pairVerificationReason(pair)],
      ["field.operational_status", status(shownStatus(pair))],
      ["field.terminal_cause", status((pair.pair_state || {}).terminal_cause)],
      ["field.current_text_availability", status(pair.current_text_availability)],
      ["field.verification_basis", pairEvidenceCell(pair)],
      ["field.source_version", pairArxivVersion(pair)],
      ["field.result_class", status(verification.result_class)], ["field.evidence_scope", status(verification.scope || verification.evidence_scope)],
    ]));
    const rejectedJury2Attempts = pair.rejected_jury2_attempts || [];
    if (rejectedJury2Attempts.length) {
      const rejected = el("div", {class: "cv-jury2-rejected-list"});
      rejectedJury2Attempts.forEach(item => {
        const review = item.jury2_review || {};
        rejected.append(add(
          el("section", {class: `cv-reason-block ${classFor(item.jury1_outcome)}`}),
          el("h4", {}, `${t("field.model_cycle")} ${item.candidate_cycle ?? t("value.not_recorded")}`),
          detailList([
            ["field.jury1", attributedVerdict(item.jury1_outcome, item.proposal)],
            ["field.jury2", [status(review.event_type), modelText(review)].filter(Boolean).join(" · ")],
            ["field.jury2_unrelated_passages", unrelatedPassages(review)],
            ["field.reason", review.reason],
          ]),
        ));
      });
      drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.jury2_rejected_attempts")), rejected));
    }
    const evidence = evidenceCard(pair, decision, verification);
    if (evidence) drawer.append(evidence);
    const requests = new Map((pair.logical_requests || []).map(request => [request.logical_request_id, request]));
    if (rejectedJury1Attempts.length) {
      const rejected = el("div", {class: "cv-jury1-rejected-list"});
      rejectedJury1Attempts.forEach(item => {
        rejected.append(add(
          el("section", {class: `cv-reason-block ${classFor("unresolved")}`}),
          el("h4", {}, `${t("field.model_cycle")} ${item.candidate_cycle ?? t("value.not_recorded")}`),
          detailList([
            ["field.model_stage", item.stage ? status(item.stage) : t("value.not_recorded")],
            ["field.rejection_cause", item.cause || item.state_cause || t("value.not_recorded")],
          ]),
        ));
      });
      drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.rejected_proposals")), el("p", {}, t("attention.jury1_guard")), rejected));
    }
    const stages = [];
    if (provenance.proposal) {
      stages.push({label: t("field.jury1"), attribution: provenance.proposal, request: requests.get(provenance.proposal.logical_request_id), result: outcomeKey(pair, decision.outcome || outcome(pair))});
    }
    (provenance.jury2_reviews || []).forEach(review => stages.push({label: t("field.jury2"), attribution: review, request: requests.get(review.logical_request_id), result: review.event_type || review.answer || review.technical_result, unrelated: unrelatedPassages(review)}));
    drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.model_timeline")), timeline(stages, item => {
      const request = item.request || {};
      const details = [request.stage ? status(request.stage) : "", request.candidate_cycle ? `${t("field.model_cycle")}: ${request.candidate_cycle}` : "", item.result ? status(item.result) : "", item.unrelated ? `${t("field.jury2_unrelated_passages")}: ${item.unrelated}` : ""].filter(Boolean);
      return {title: `${item.label} · ${modelText(item.attribution) || t("value.not_recorded")}`, detail: details.join(" · ")};
    }, guardTerminated ? "" : t("value.not_recorded")), detailList([
      ["field.finalization", status(finalizer.status || finalizer.resolution)],
      ["field.terminal_cause", status(finalizer.terminal_cause || finalizer.cause)],
      ["field.owner", t("value.deterministic_controller")],
    ])));
    const terminalByAttempt = new Map((pair.dispatch_events || []).filter(event => event.dispatch_attempt_id && ["completed", "failed"].includes(event.event_type)).map(event => [event.dispatch_attempt_id, event]));
    const attempts = (pair.dispatch_attempts || []).map(attempt => {
      const request = requests.get(attempt.logical_request_id) || {}, terminal = terminalByAttempt.get(attempt.dispatch_attempt_id) || {}, payload = terminal.payload || {};
      return {attempt, request, terminal, detail: [request.candidate_cycle ? `${t("field.model_cycle")}: ${request.candidate_cycle}` : "", status(terminal.event_type), status(payload.technical_result)].filter(Boolean).join(" · ")};
    });
    if (attempts.length) drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.attempt_history")), timeline(attempts, item => ({title: `${status(item.request.stage)} · ${modelText(item.attempt) || t("value.not_recorded")}`, detail: item.detail}))));
    drawer.append(audit({claim_id: pair.claim_id, ref_id: pair.ref_id, pair_state: pair.pair_state, verification, decision, provenance, rejected_jury1_attempts: pair.rejected_jury1_attempts, rejected_jury2_attempts: pair.rejected_jury2_attempts, logical_requests: pair.logical_requests, jury1_rejections: pair.jury1_rejections, dispatch_attempts: pair.dispatch_attempts, dispatch_events: pair.dispatch_events}));
    presentPairDrawer(pair);
    styleSubsections(drawer,"file");
    closeButton.focus();
  };
  // Third-party pages about a cited work: a pointer for the reader, never evidence.
  const secondhandLink = item => /^https?:\/\//i.test(item.url || "")
    ? el("a", {href: item.url, target: "_blank", rel: "noopener noreferrer"}, item.url) : item.url;
  const secondhandCard = items => {
    if (!items.length) return null;
    const list = el("div", {class: "cv-structured"});
    items.forEach(item => list.append(add(
      el("div", {class: "cv-structured-item"}),
      el("p", {}, `${item.source_display_id} · ${t(`secondhand.${item.agent_stance}`)}`),
      add(el("p", {}), secondhandLink(item)),
      quote(item.quote),
    )));
    return add(el("section", {class: "cv-card cv-secondhand"}),
      el("h3", {class: "cv-section-title"}, t("secondhand.warning")),
      el("p", {}, t("secondhand.not_evidence")), list);
  };
  const aggregateCard = (block, claimPairs) => {
    const setBadge = badge(block.set_badge);
    const unread = block.unread_source_display_ids || [];
    const stars = (unread.length ? [t("aggregate.unread_source", {sources: unread.join(", ")})] : [])
      .concat((block.caveats || []).map(caveat => t(`aggregate.${caveat.kind}`, {sources: caveat.source_display_ids.join(", ")})));
    const notApplied = {set_rules: "aggregate.supports_not_applied",
      claim_notes: "aggregate.claim_notes_not_applied",
      provider_error: "aggregate.provider_error",
      provider_unavailable: "aggregate.provider_unavailable"}[block.not_applied_reason];
    if (notApplied) {
      setBadge.setAttribute("title", t(notApplied));
      setBadge.setAttribute("aria-label", `${status(block.set_badge)} ${t(notApplied)}`);
    }
    if (block.set_badge === "mixed") {
      setBadge.setAttribute("title", stars.join("; "));
      setBadge.setAttribute("aria-label", `${status("mixed")} ${stars.join("; ")}`);
    }
    const sources = el("div", {class: "cv-structured"});
    (block.sources || []).forEach(row => sources.append(add(
      el("div", {class: `cv-structured-item ${classFor(row.unread ? "unread" : row.single_outcome)}`}),
      el("h3", {}, [row.source_display_id, status(row.scope)].filter(Boolean).join(" · ")),
      add(el("p", {}), outcomeBadge(claimPairs.find(pair => pair.ref_id === row.ref_id && (pair.scope ?? null) === (row.scope ?? null)),
        row.unread ? "unread" : row.single_outcome), row.assurance ? badge(row.assurance) : null),
    )));
    const passages = (block.supporting_passages || []).map(passage => add(el("figure", {}),
      el("figcaption", {}, [passage.passage_id, passage.source_display_id || passage.source_label].filter(Boolean).join(" · ")),
      quote(passage.text)));
    return add(el("section", {class: "cv-card cv-aggregate-block"}),
      el("h3", {class: "cv-section-title"}, t("heading.aggregate_set")),
      add(el("div", {class: "cv-aggregate-verdict"}), setBadge),
      el("h4", {}, t("aggregate.sources")), sources,
      detailList([
        ["aggregate.passages_used", passages],
        ["aggregate.missing_parts", block.missing_parts || []],
        ["aggregate.author_owned_parts", block.author_owned_parts || []],
        ["aggregate.unread_sources", block.unread_source_display_ids || []],
        ["aggregate.caveats", block.set_badge === "mixed" ? stars.slice(unread.length)
          : notApplied ? [t(notApplied)] : []],
      ]));
  };
  const showClaim = (item, source) => {
    const closeButton = startDrawer(excerpt(claimText(item)), source);
    const pairs = byClaim.get(item.claim.id) || [];
    const orphans = orphanCitations(item);
    if (orphans.length) drawer.append(orphanCard(orphans, pairs.length > 0));
    const ambiguous = ambiguousCitations(item);
    if (ambiguous.length) drawer.append(ambiguousCard(ambiguous, pairs.length > 0));
    drawer.append(detailCard("heading.claim_considered", [["field.claim_text", quote(claimText(item))], ["field.claim_scope", status(item.claim.claim_scope)]]));
    const parserProvenance = [];
    if (item.claim.parser_sentence_index !== undefined && item.claim.parser_sentence_index !== null) parserProvenance.push(t("value.sentence_number", {number: item.claim.parser_sentence_index}));
    if (item.claim.marker_group_index !== undefined && item.claim.marker_group_index !== null && item.claim.marker_group_count) parserProvenance.push(t("value.marker_group", {number: Number(item.claim.marker_group_index) + 1, total: item.claim.marker_group_count}));
    drawer.append(detailCard("heading.extracted_text", [["field.original_sentence", quote(item.claim.sentence)], ["field.citation_marker", item.claim.marker_raw], ["field.parser_provenance", parserProvenance.length ? parserProvenance : t("value.not_recorded")]]));
    const verdicts = el("div", {class: "cv-structured"});
    pairs.forEach(pair => {
      const sourceItem = sourceById.get(pair.ref_id);
      const button = el("button", {type: "button", class: `cv-structured-item cv-verdict-card cv-pair-verdict ${classFor(outcome(pair))}`});
      button.append(el("h3", {}, `${sourceLabel(sourceItem)} · ${status(pair.scope)}`), el("p", {}, `${status(outcomeKey(pair, outcome(pair)))} · ${modelsFor([pair])}`));
      button.addEventListener("click", () => openLinkedPair(pair,button,item)); verdicts.append(button);
    });
    drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.pair_verdicts")), verdicts));
    if (item.aggregate) drawer.append(aggregateCard(item.aggregate, byClaim.get(item.claim.id) || []));
    const indirect = secondhandCard(secondhand.filter(row => row.claim_id === item.claim.id));
    if (indirect) drawer.append(indirect);
    drawer.append(audit({claim_id: item.claim.id, parser_sentence_index: item.claim.parser_sentence_index, marker_raw: item.claim.marker_raw}));
    presentClaimDrawer(item,pairs);
    styleSubsections(drawer,"file");
    closeButton.focus();
  };
  const resolveText = attempt => {
    const match = attempt.metadata_match || {};
    return [status(attempt.status || attempt.outcome || attempt.result), attempt.matched_title, match.matched_year ? t("value.year_inline", {year: match.matched_year}) : "", attempt.reason].filter(Boolean).join(" · ");
  };
  const fetchText = attempt => [status(attempt.outcome), attempt.status_code ? t("value.http_status", {code: attempt.status_code}) : "", attempt.paywalled ? t("value.paywall") : "", attempt.challenge_blocked ? t("value.challenge") : "", attempt.reason].filter(Boolean).join(" · ");
  const resolverCandidate = resolve => ((resolve.evidence_profile || {}).best_candidate || {});
  const resolverMetadata = resolve => resolve.metadata_match || (resolve.evidence_profile || {}).metadata_match || resolverCandidate(resolve).metadata_match || {};
  const titleDiscrepancyNode = resolve => {
    const advisory = resolve.title_discrepancy;
    if (!advisory || advisory.version !== 1 || !Array.isArray(advisory.records)) return null;
    const labels = {
      probable_translation: "title_discrepancy.probable_translation",
      same_language_discrepancy: "title_discrepancy.same_language_discrepancy",
      language_undetermined: "title_discrepancy.language_undetermined",
    };
    const label = Object.hasOwn(labels, advisory.kind) ? labels[advisory.kind] : null;
    if (!label) return null;
    const languages = new Set(["en", "de", "fr", "es", "it", "pt", "nl"]);
    const language = value => languages.has(value)
      ? t(`title_language.${value}`)
      : t("title_language.unknown");
    const details = el("dl", {class: "cv-detail-list"});
    details.append(
      el("dt", {}, t("title_discrepancy.cited_title_language")),
      el("dd", {}, language(advisory.cited?.language)),
    );
    advisory.records.forEach(record => {
      if (!record || typeof record.title !== "string" || !record.title.trim()) return;
      details.append(
        el("dt", {}, t("title_discrepancy.record_title_language", {title: record.title})),
        el("dd", {}, language(record.language)),
      );
    });
    return add(
      el("section", {class: "cv-comparison-panel"}),
      el("h4", {}, t("title_discrepancy.heading")),
      el("p", {}, t(label)),
      details,
    );
  };
  const isVerifiableManifestEntry = entry => ["fulltext", "full_text", "abstract", "abstract_only"].includes(entry.tier)
    || (entry.tier === "web" && entry.origin === "googlebooks");
  // An attestation made in this run wins; one reused from the Library is dated, never a bare "confirmed".
  const operatorAttestationReuseDate = item => {
    const attested = (item.manifest_entries || []).filter(entry => entry && entry.identity_status === "operator_attested");
    const reused = attested.map(entry => ((item.library_reuse || {}).texts_checked || {})[entry.source_text_id]);
    return attested.length && reused.every(Boolean) ? reused[0] : null;
  };
  // Identity warnings the user explicitly accepted when supplying the text.
  const acceptedIdentityWarnings = item => [...new Set((item.manifest_entries || [])
    .filter(entry => entry && entry.identity_status === "operator_attested" && typeof entry.accepted_identity_warnings === "string")
    .flatMap(entry => entry.accepted_identity_warnings.split(",").filter(Boolean)))];
  const acceptedIdentityWarningText = item => acceptedIdentityWarnings(item).map(warning => t("identity_warning." + code(warning))).join("; ");
  const sourceIdentityStatus = item => {
    if ((item.manifest_entries || []).some(entry => entry && entry.identity_status === "operator_attested")) {
      if (acceptedIdentityWarnings(item).length) return "operator_attested_warned";
      return operatorAttestationReuseDate(item) ? "operator_attested_reused" : "operator_attested";
    }
    const adjudication = ((item.resolve || {}).evidence_profile || {}).bibliographic_adjudication;
    const found = adjudication && typeof adjudication === "object"
      ? (["identified", "identified_with_errors"].includes(adjudication.identity_status) ? "identified" : "unverified")
      : (item.resolve || {}).status;
    // Never "found" over a record Python does not count as confirmed.
    return ["identified", "resolved"].includes(found) && item.identity_confirmed_automatically === false
      ? "unverified" : found;
  };
  const sourceIdentityAutomaticallyConfirmed = item => {
    if (item.identity_confirmed_automatically === false) return false;
    const resolve = item.resolve || {};
    const adjudication = (resolve.evidence_profile || {}).bibliographic_adjudication;
    return adjudication && typeof adjudication === "object"
      ? ["identified", "identified_with_errors"].includes(adjudication.identity_status)
      : resolve.status === "resolved";
  };
  const preferredManifestEntry = item => {
    const entries = (item.manifest_entries || []).filter(isVerifiableManifestEntry), selected = entries.find(entry => entry.selected_for_verification);
    if (selected) return selected;
    const rank = {fulltext: 0, full_text: 0, abstract: 1, abstract_only: 1, web: 2};
    return entries.reduce((best, entry) => !best || (rank[entry.tier] ?? 99) < (rank[best.tier] ?? 99) ? entry : best, null);
  };
  const bestTier = item => (preferredManifestEntry(item) || {}).tier || "";
  const sourceTextAvailability = item => item.current_text_availability || "unknown";
  const sourceTextAvailabilityDetail = item => {
    const availability = sourceTextAvailability(item);
    const key = `availability.${availability}.detail`;
    return typeof loc().messages[key] === "string" ? t(key) : "";
  };
  const droppedSourceText = item => {
    const dropped = item.dropped_source_text;
    if (!dropped) return null;
    return t(dropped.reason === "file_missing" ? "value.dropped_text_missing" : "value.dropped_text_changed", {tier: status(dropped.tier)});
  };
  const librarySkipText = item => (item.manifest_entries || [])
    .filter(entry => entry && entry.library_skip_reason)
    .map(entry => t(`value.library_skip_${code(entry.library_skip_reason)}`, {tier: status(entry.tier)}))
    .join(" ");
  const sourceTextAvailabilityBadge = item => badge(sourceTextAvailability(item));
  const missingVerdict = pair => pair.missing_verdict ? t(`missing_verdict.${pair.missing_verdict}`) : "";
  // Jury 1's verdict kept although Jury 2 refused its passages or did not settle their pertinence: the note names why.
  const openPertinence = pair => {
    const assurance = (pair.verification || {}).assurance;
    if (acceptedDespiteRefusal(pair)) return "accepted_despite_refusal";
    return ["pertinence_unchecked", "pertinence_uncertain"].includes(assurance) ? assurance : "";
  };
  const pairVerificationReason = pair => {
    if (openPertinence(pair)) return status(openPertinence(pair));
    if (pair.missing_verdict) return missingVerdict(pair);
    const cause = (pair.pair_state || {}).terminal_cause;
    return cause ? status(cause) : "";
  };
  const libraryReuseText = date => date ? t("value.library_reuse", {date}) : null;
  const arxivVersionNode = (entry, reference = {}) => {
    const version = (entry || {}).arxiv_version;
    if (!version || typeof version !== "object" || !Number.isSafeInteger(version.version) || version.version <= 0
      || !/^(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*\/\d{7})$/i.test(version.arxiv_id || "")) return null;
    const versionedUrl = "https://arxiv.org/pdf/" + version.arxiv_id + "v" + version.version;
    if (version.versioned_url !== versionedUrl) return null;
    const date = /^\d{4}-\d{2}-\d{2}$/.test(version.version_date || "") ? version.version_date : "";
    const label = t("version.arxiv", {version: version.version}) + (date ? " · " + date : "");
    const details = add(el("div", {class: "cv-table-secondary"}), el("a", {href: versionedUrl, target: "_blank", rel: "noopener noreferrer"}, label));
    const observed = version.latest_observation || {};
    const observedIds = new URLSearchParams(String(observed.request_url || "").split("?")[1] || "").getAll("id_list");
    if (Number.isSafeInteger(version.latest_version) && version.latest_version > version.version
      && /^https:\/\/export\.arxiv\.org\/api\/query\?/.test(observed.request_url || "")
      && observedIds.length === 1 && observedIds[0] === version.arxiv_id
      && /^[a-f0-9]{64}$/.test(observed.response_sha256 || "")) {
      details.append(el("div", {}, t("version.newer_recorded", {version: version.latest_version})));
    }
    const citedYear = reference.year || reference.ay_year;
    const versionYear = date ? Number(date.slice(0, 4)) : null;
    if (Number.isInteger(citedYear) && versionYear && citedYear < versionYear) {
      details.append(el("div", {}, t("version.citation_year_predates", {cited_year: citedYear, version_year: versionYear})));
    }
    return details;
  };
  // What the reader can do, as decided by the projection; each sentence once.
  const nextStepRows = () => (state.projection.remediation || {}).next_steps || [];
  const nextStepLines = rows => [...new Set(rows.map(row => row.step))].map(step =>
    el("p", {class: "rd-next-step"}, `${t("next_step.prefix")} ${t("next_step." + step)}`));
  const versionNoteText = (entry, judged = true) => {
    const note = (entry || {}).version_note;
    if (!note) return null;
    const suffix = !note.provisional ? "_official" : note.read && judged ? "" : "_unread";
    return t(`version.note.${note.version}${suffix}`);
  };
  const pairTextEntry = pair => {
    const source = sourceById.get(pair.ref_id);
    if (!source) return null;
    const representativeId = (pair.verification || {}).representative_candidate_id;
    const representative = representativeId ? (pair.candidates || []).find(candidate => candidate.candidate_id === representativeId) : null;
    if (representativeId && !representative) return null;
    const hashes = new Set((representative ? [representative] : (pair.logical_requests || [])).map(item => item.source_hash).filter(hash => /^[a-f0-9]{64}$/.test(hash || "")));
    if (hashes.size !== 1) return null;
    const hash = [...hashes][0];
    const entries = (source.manifest_entries || []).filter(entry => isVerifiableManifestEntry(entry) && entry.sha256 === hash);
    const entry = entries.find(item => item.selected_for_verification) || (entries.length === 1 ? entries[0] : null);
    return entry || null;
  };
  const pairArxivVersion = pair => arxivVersionNode(pairTextEntry(pair), sourceById.get(pair.ref_id)?.reference);
  const scoreText = value => typeof value === "number" ? new Intl.NumberFormat(localeId, {maximumFractionDigits: 3}).format(value) : value;
  const comparisonPanel = (titleKey, entries, extraClass = "") => {
    const details = detailList(entries);
    return add(
      el("section", {class: `cv-comparison-panel ${extraClass}`.trim()}),
      el("h4", {}, t(titleKey)),
      details.childElementCount ? details : el("p", {class: "cv-empty-value"}, t("value.not_recorded")),
    );
  };
  const bibliographicIntegrityCard = resolve => {
    const assessment = resolve && resolve.bibliographic_integrity
      && typeof resolve.bibliographic_integrity === "object"
      ? resolve.bibliographic_integrity : null;
    const fields = assessment && assessment.fields && typeof assessment.fields === "object"
      ? Object.entries(assessment.fields) : [];
    const pmlrAuthorOmission = pmlrAuthorOmissionNotice(resolve);
    const bylineNotice = corroboratedEditionBylineNotice(resolve);
    const fieldNodes = fields.map(([name, field]) => {
      const provenance = field.provenance || {};
      const provenanceText = Object.entries(provenance)
        .filter(([, value]) => typeof value === "string" && value.length)
        .map(([key, value]) => `${key}: ${value}`).join(" · ");
      return card(
        el("h4", {}, t(`integrity.field.${name}`)),
        detailList([
          ["field.cited", field.cited],
          ["field.observed", field.observed],
          ["field.bibliographic_field_status", status(field.status)],
          ["field.reason", integrityReason(field.reason)],
          ["field.provenance", provenanceText],
        ]),
      );
    });
    return card(
      el("h3", {class: "cv-section-title"}, t("heading.bibliographic_integrity")),
      detailList([
        ["field.bibliographic_integrity_status", status(assessment?.status || "NOT_ASSESSED")],
        ["field.complete", t(assessment?.complete === true ? "status.yes" : "status.no")],
        ["field.identity", assessment?.source_identity],
        ["field.source_identity_state", assessment?.source_identity_state],
        ["field.resolution_basis", assessment?.resolution_basis],
      ]),
      ...fieldNodes,
      ...(pmlrAuthorOmission ? [card(
        el("h4", {}, t("integrity.pmlr_author_omission.title")),
        el("p", {}, t("integrity.pmlr_author_omission.copy")),
        el("a", {href: pmlrAuthorOmission.url, target: "_blank", rel: "noopener noreferrer"},
          t("integrity.pmlr_author_omission.link")),
      )] : []),
      ...(bylineNotice ? [card(
        el("h4", {}, t(bylineNotice.terminal ? "integrity.terminal_author_omission.title"
          : "integrity.corroborated_edition_omission.title")),
        el("p", {}, t(bylineNotice.terminal ? "integrity.terminal_author_omission.copy"
          : bylineNotice.disjoint ? "integrity.reason.authors_disjoint_on_declared_doi"
            : bylineNotice.shorter ? "integrity.reason.author_list_shorter_than_corroborated_edition"
              : "integrity.corroborated_edition_omission.copy")),
        el("a", {
          href: bylineNotice.url,
          target: "_blank",
          rel: "noopener noreferrer",
        }, t(`integrity.corroborated_edition_omission.link.${bylineNotice.provider}`)),
      )] : []),
    );
  };
  const pmlrAuthorOmissionNotice = resolve => {
    const field = resolve?.bibliographic_integrity?.fields?.authors;
    const provenance = field?.provenance || {};
    const url = provenance.record_value;
    if (field?.status !== "mismatch"
      || field?.reason !== "authors_internal_omission_pmlr_companion"
      || provenance.provider !== "pmlr" || provenance.record_scheme !== "url"
      || provenance.metadata_field !== "citation_author+bibtex.author"
      || typeof url !== "string"
      || !/^https:\/\/proceedings\.mlr\.press\/v\d+\/[A-Za-z0-9._-]+\.html$/.test(url)) return null;
    return {url};
  };
  const corroboratedEditionBylineNotice = resolve => {
    const field = resolve?.bibliographic_integrity?.fields?.authors;
    const provenance = field?.provenance || {};
    const record = provenance.record_value;
    const shorter = field?.status === "unverified"
      && field?.reason === "author_list_shorter_than_corroborated_edition"
      && provenance.provider === "neurips_search" && provenance.metadata_field === "citation_author";
    const omission = field?.status === "mismatch"
      && field?.reason === "authors_internal_omission_corroborated_edition";
    const terminal = field?.status === "mismatch"
      && field?.reason === "authors_terminal_omission_corroborated_edition";
    const disjoint = field?.status === "mismatch" && field?.reason === "authors_disjoint_on_declared_doi";
    if ((!shorter && !omission && !terminal && !disjoint)
      || typeof record !== "string" || !record || record.trim() !== record) return null;
    if (terminal && (provenance.provider !== "neurips_search"
      || provenance.record_scheme !== "url"
      || provenance.metadata_field !== "citation_author")) return null;
    if (provenance.provider === "crossref"
      && provenance.record_scheme === "doi"
      && provenance.metadata_field === "author") {
      const match = /^(10\.\d{4,9})\/(.+)$/i.exec(record);
      if (!match) return null;
      const suffixParts = match[2].split("/");
      if (suffixParts.some(part => !part || part === "." || part === ".."
        || /[\u0000-\u0020\u007f]/.test(part))) return null;
      return {
        provider: "crossref",
        disjoint,
        terminal,
        url: `https://doi.org/${[match[1], ...suffixParts].map(encodeURIComponent).join("/")}`,
      };
    }
    if (disjoint) return null;
    if (provenance.provider === "openreview_search"
      && provenance.record_scheme === "openreview_id"
      && provenance.metadata_field === "content.authors"
      && /^[A-Za-z0-9_-]+$/.test(record)) {
      return {
        provider: "openreview",
        terminal,
        url: `https://openreview.net/forum?id=${record}`,
      };
    }
    if (provenance.provider === "neurips_search"
      && provenance.record_scheme === "url"
      && ["paper-authors", "citation_author"].includes(provenance.metadata_field)) {
      let parsed;
      try {
        parsed = new URL(record);
      } catch (_) {
        return null;
      }
      const landingPath = provenance.metadata_field === "citation_author"
        ? /^\/paper_files\/paper\/\d{4}\/hash\/[0-9a-f]{32}-Abstract(?:-Conference)?\.html$/
        : /^\/(?:paper|paper_files\/paper)\/\d{4}\/hash\/[0-9a-f]{32}-Abstract(?:-Conference)?\.html$/i;
      if (parsed.protocol !== "https:"
        || parsed.hostname !== "proceedings.neurips.cc"
        || parsed.username || parsed.password || parsed.port
        || parsed.search || parsed.hash
        || parsed.href !== record
        || parsed.href !== `https://proceedings.neurips.cc${parsed.pathname}`
        || !landingPath.test(parsed.pathname)) {
        return null;
      }
      return {provider: "neurips", url: parsed.href, shorter, terminal};
    }
    return null;
  };

  // The admission note is stored in English; this one is a reader caveat, so it is translated.
  const identityNoteText = entry => entry.identity_note && entry.identity_note.replace("text supplied by an agent or automated tool and matched by title only; the author was not confirmed", t("value.agent_page_title_only"));
  const showSource = (item, source) => {
    const closeButton = startDrawer(sourceLabel(item), source);
    if (!(item.claim_ids || []).length) {
      const usage = sourceUsage(item);
      drawer.append(card(
        el("h3", {class: "cv-section-title"}, t("filter.usage")),
        add(el("div", {class: "cv-source-usage-notice"}), badge(usage), el("p", {},
          usage === "table_only" ? t("usage.table_only_explanation") : t("usage.uncited_explanation"))),
      ));
    }
    const reference = item.reference || {}, resolve = item.resolve || {};
    const adjudication = ((resolve.evidence_profile || {}).bibliographic_adjudication || {});
    const reviewLabels = item.bibliographic_review_labels || [];
    const refutationText = (adjudication.refutations || []).map(refutation =>
      [status(refutation.kind), refutation.field, refutation.cited_value, refutation.observed_value, refutation.source].filter(Boolean).join(" · ")
    );
    const attempts = [...(resolve.attempts || []), ...(resolve.resolver_attempts || [])];
    const candidate = resolverCandidate(resolve), match = resolverMetadata(resolve), acquired = preferredManifestEntry(item);
    const returnedAuthors = resolve.matched_authors || candidate.authors;
    const returnedAuthorList = Array.isArray(returnedAuthors) ? returnedAuthors.filter(Boolean) : [];
    const returnedAuthorText = typeof returnedAuthors === "string" ? returnedAuthors.trim() : "";
    const matchedAuthors = returnedAuthorList.length
      ? returnedAuthorList
      : returnedAuthorText || (match.matched_first_author ? t("value.first_author_only", {author: match.matched_first_author}) : null);
    const texts = (item.manifest_entries || []).filter(isVerifiableManifestEntry).map(entry => [status(entry.tier), entry.extraction_method, entry.char_count ? t("value.character_count", {count: entry.char_count}) : "", identityNoteText(entry)].filter(Boolean).join(" · "));
    const comparison = add(
      el("div", {class: "cv-comparison-grid"}),
      comparisonPanel("heading.parsed_search_input", [
        ["field.bibliography", reference.raw_entry || reference.title],
        ["field.title", reference.title],
        ["field.parsed_first_author", reference.ay_surname],
        ["field.year", reference.year || reference.ay_year],
        ["field.doi", reference.doi],
        ["field.source_url", reference.url],
        ["field.source_type", reference.source_type ? status(reference.source_type) : null],
      ]),
      comparisonPanel("heading.resolver_output", [
        ["field.identity", add(badge(resolve.status), resolve.retracted === true ? badge("retracted") : null)],
        ["field.resolution_provider", (resolve.via || resolve.provider) ? status(resolve.via || resolve.provider) : null],
        ["field.library_reuse", libraryReuseText((item.library_reuse || {}).resolution_checked)],
        ["field.saved_answers", item.saved_answers_date ? t("value.saved_answers", {date: item.saved_answers_date}) : null],
        ["field.matched_title", resolve.matched_title || candidate.title],
        ["field.matched_authors", matchedAuthors],
        ["field.matched_venue", match.matched_venue],
        ["field.matched_year", match.matched_year],
        ["field.match_score", scoreText(match.score)],
        ["field.title_overlap", scoreText(match.title_overlap)],
        ["field.resolution_basis", resolve.resolution_basis ? status(resolve.resolution_basis) : null],
        ["field.identity_reason", resolve.reason],
        ["field.bibliographic_verdict", verdictBadge(item)],
        ["field.bibliographic_verdict_notes", verdictNotes(item)],
        ["field.retraction_registry_note", item.retraction_registry_reinstated === true ? t("value.retraction_registry_reinstated") : null],
        ["field.bibliographic_review_labels", reviewLabels.map(reviewLabelText)],
        ["field.fabrication_risk", resolve.fabrication_risk ? status(resolve.fabrication_risk) : tagStatus(resolve)],
        ["field.bibliographic_adjudication", adjudication.outcome ? status(adjudication.outcome) : null],
        ["field.check_status", adjudication.check_status ? status(adjudication.check_status) : null],
        ["field.correction_status", adjudication.correction_status ? status(adjudication.correction_status) : null],
        ["field.refutations", refutationText],
      ]),
      titleDiscrepancyNode(resolve),
      comparisonPanel("heading.acquired_text", acquired ? [
        ["field.evidence_scope", status(acquired.tier)],
        ["field.acquisition_origin", acquired.origin ? status(acquired.origin) : null],
        ["field.source_location", acquired.source_ref || acquired.source_url || acquired.url],
        ["field.source_version", arxivVersionNode(acquired, reference)],
        ["field.version_note", versionNoteText(acquired)],
        ["field.extraction_method", acquired.extraction_method],
        ["field.library_reuse", libraryReuseText(((item.library_reuse || {}).texts_checked || {})[acquired.source_text_id])],
        ["field.page_unchanged", (item.texts_unchanged || []).includes(acquired.source_text_id) ? t("value.page_unchanged") : null],
        ["field.character_count", acquired.char_count ? t("value.character_count", {count: acquired.char_count}) : null],
        ["field.identity", acquired.identity_status ? badge(acquired.identity_status) : null],
        ["field.identity_corroboration", identityNoteText(acquired)],
      ] : [], "cv-comparison-wide"),
    );
    drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.source_comparison")), comparison));
    drawer.append(bibliographicIntegrityCard(resolve));
    const venueFinding = venueNotice(item);
    if (venueFinding) {
      const noticeLink = value => el("a", {href: value.url, target: "_blank", rel: "noopener noreferrer"},
        [value.venue, value.year, value.track ? t(`venue_notice.track.${value.track}`) : null]
          .filter(Boolean).join(" · "));
      drawer.append(card(
        el("h3", {class: "cv-section-title"}, t("heading.venue_notice")),
        el("p", {}, t("venue_notice.copy")),
        detailList([
          ["field.venue_notice_status", badge("venue_discrepancy")],
          ["field.venue_notice_consulted", noticeLink(venueFinding.consulted)],
          ["field.venue_notice_documented", noticeLink(venueFinding.documented)],
        ]),
      ));
    }
    const publication = publishedEdition(item);
    if (publication) {
      const contrast = item.published_edition_data_contrast === true;
      const series = publication.publication.url.startsWith("https://proceedings.mlr.press/") ? "PMLR" : "NeurIPS";
      const coordinates = publication.publication.volume !== null && publication.publication.pages !== null
        ? ` · ${series} ${publication.publication.volume}:${publication.publication.pages}` : "";
      const editionHeading = el("h3", {class: "cv-section-title"});
      editionHeading.append(contrast
        ? el("span", {class: "cv-publication-data-contrast"}, t("heading.published_edition_contrast"))
        : document.createTextNode(t("heading.published_edition")));
      drawer.append(card(
        editionHeading,
        ...(contrast ? [el("p", {}, t("published_edition.contrast_copy"))] : []),
        ...(publication.binding_basis === "publisher_linked_pdf_alternate_title"
          ? [el("p", {}, t("published_edition.linked_pdf_copy"))]
          : contrast ? [] : [el("p", {}, t("published_edition.copy"))]),
        detailList([
          ["field.published_edition_cited", `${publication.cited.venue} ${publication.cited.year}`],
          ["field.published_edition_record", el("a", {href: publication.publication.url, target: "_blank", rel: "noopener noreferrer"},
            `${publication.publication.venue} ${publication.publication.year}${coordinates}`)],
          ["field.preprint_registration", el("a", {href: publication.sources[0].request_url, target: "_blank", rel: "noopener noreferrer"}, t("field.preprint_registration"))],
          ...(publication.binding_basis === "publisher_linked_pdf_alternate_title"
            ? [["field.published_edition_pdf", el("a", {href: publication.sources[2].request_url, target: "_blank", rel: "noopener noreferrer"}, t("field.published_edition_pdf"))]]
            : []),
        ]),
      ));
    }
    drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.resolution_search")), detailList([["field.query_display", resolve.query_display]]), timeline(attempts, attempt => ({title: status(attempt.via || attempt.provider || attempt.stage), detail: resolveText(attempt)}))));
    drawer.append(card(el("h3", {class: "cv-section-title"}, t("heading.source_acquisition")), detailList([["field.text_availability", sourceTextAvailabilityBadge(item)], ["field.availability_explanation", sourceTextAvailabilityDetail(item)], ["field.full_text_existence", item.no_full_text_exists ? t("value.no_full_text_exists") : null], ["field.dropped_text", droppedSourceText(item)], ["field.fetch_request", item.fetch_request_unanswered ? t("value.fetch_request_unanswered") : null], ["field.text_available", texts], ["field.library_not_saved", librarySkipText(item)], ["field.used_by", (item.claim_ids || []).map(id => excerpt(claimText(claimById.get(id))))]]), timeline(item.fetch_attempts || [], attempt => ({title: status(attempt.method || attempt.origin), detail: fetchText(attempt)}))));
    drawer.append(audit({ref_id: item.reference.id, resolve, manifest_entries: item.manifest_entries, fetch_attempts: item.fetch_attempts}));
    summarizeSourceDrawer(item);
    styleSubsections(drawer,"file");
    closeButton.focus();
  };

  const table = (columns, rows, open) => {
    const head = el("tr"); columns.forEach(column => head.append(el("th", {scope: "col"}, t(column.label))));
    const body = el("tbody");
    rows.forEach(row => {
      const tr = el("tr", open ? {tabindex: "0"} : {});
      tr._reportItem = row;
      columns.forEach(column => { const td = el("td"); const value = column.value(row); td.append(value instanceof Node ? value : textNode(value)); tr.append(td); });
      if (open) { tr.addEventListener("click", () => open(row, tr)); tr.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(row, tr); } }); }
      body.append(tr);
    });
    return add(el("div", {class: "cv-table-wrap"}), add(el("table"), add(el("thead"), head), body));
  };
  const primary = (main, secondary) => add(el("div"), el("div", {class: "cv-table-primary"}, main), secondary ? el("div", {class: "cv-table-secondary"}, secondary) : null);
  const filters = (items, fields) => {
    const controls = el("div", {class: "cv-filters"});
    const filterField = (labelText, control) => add(el("div", {class: "cv-filter-field"}), el("label", {}, labelText), control);
    fields.forEach(field => {
      const select = el("select", {"aria-label": t(field.label)}); select.append(el("option", {value: ""}, t("filter.all")));
      const choices = new Map();
      (field.options || []).forEach(option => choices.set(option.value, option));
      if (!field.fixed) {
        [...new Set(items.map(field.get).filter(Boolean).map(String))].sort().forEach(value => {
          if (!choices.has(value)) choices.set(value, {value});
        });
      }
      const selected = query().get(field.name);
      if (selected && !choices.has(selected)) choices.set(selected, {value: selected});
      choices.forEach(choice => select.append(el("option", {value: choice.value, selected: query().get(field.name) === choice.value ? "" : undefined}, choice.label ? t(choice.label) : field.status ? status(choice.value) : choice.value)));
      select.addEventListener("change", () => setQuery(field.name, select.value)); controls.append(filterField(t(field.label), select));
    });
    return controls;
  };
  const match = (items, fields) => items.filter(item => {
    return fields.every(field => {
      const selected = query().get(field.name);
      return !selected || (field.matches ? field.matches(item, selected) : String(field.get(item) || "") === selected);
    });
  });
  const metricCard = (value, key, stateCode = "neutral", destination) => {
    const node = el(destination ? "button" : "section", {class: `cv-card cv-metric ${classFor(stateCode)}${destination ? " cv-metric-link" : ""}`, type: destination ? "button" : undefined, "aria-label": destination ? t("action.open_metric", {value, label: t(key)}) : undefined});
    node.append(el("strong", {}, value), el("span", {}, t(key)));
    styleMetric(node,key);
    if (destination) node.addEventListener("click", () => navigate(destination.view, destination.params));
    return node;
  };
  const pairCounts = overview => {
    const counts = overview.pairs_by_semantic_outcome || {};
    return {...counts, unresolved: Number(counts.unresolved || 0) + Number(counts.no_outcome || 0) + Number(counts.non_decidable || 0)};
  };
  const outcomeSummaryKey = kind => `summary.outcome_${kind}`;
  const assessmentState = overview => ["green", "yellow", "red", "grey"].includes((overview.assessment || {}).state) ? overview.assessment.state : "yellow";
  const assessmentCopyKey = assessment => {
    const reasons = assessment.reason_codes || [];
    const hasBibliographicRefutation = reasons.some(code => [
      "hard.source.reference_refuted",
      "hard.source.high_fabrication_suspicion",
      "hard.source.suspected_fabricated",
    ].includes(code));
    return hasBibliographicRefutation
      ? "assessment.red.bibliographic_copy"
      : "assessment.red.copy";
  };
  // The two ends of the link between text and reference list, always to be checked.
  const linkNotes = (assessment, data) => [
    [assessment.sources_uncited, data.references_total, "assessment.sources_uncited"],
    [assessment.citations_without_source, assessment.citations_total, "assessment.citations_without_source"],
  ];
  // What stayed open is said beside the colour, without counting against the paper.
  const openNotes = (assessment, data) => [
    [assessment.sources_not_verified, data.references_total, "assessment.sources_not_verified"],
    [assessment.sources_not_judged, assessment.sources_cited, "assessment.sources_not_judged"],
    [assessment.claims_not_judged, assessment.claims_citing, "assessment.claims_not_judged"],
  ];
  const countedNotes = notes => notes.filter(([count]) => Number(count || 0) > 0)
    .map(([count, total, key]) => t(key, {count, total})).join(" · ");
  const attentionText = item => {
    const pair = (state.projection.pairs || []).find(value => value.claim_id === item.claim_id && value.ref_id === item.ref_id && (item.scope === undefined || value.scope === item.scope)) || {};
    if ((pair.pair_state || {}).terminal_cause === "jury1_guard") return t("attention.jury1_guard");
    if (pair.missing_verdict) return missingVerdict(pair);
    const decision = pair.decision || {};
    const present = value => typeof value === "string" && value.trim();
    if (outcome(pair) === "partial" && present(decision.unsupported_content)) return `${t("pair.not_established")}: ${decision.unsupported_content}`;
    if (outcome(pair) === "contradicts" && present(decision.incompatible_proposition)) return `${t("pair.source_states")}: ${decision.incompatible_proposition}`;
    return decision.narrative_reason || decision.unsupported_content || decision.incompatible_proposition || decision.explanation || decision.supported_content || status(decision.non_decidable_reason || item.semantic_outcome || item.result_class);
  };
  const DIAGNOSTIC_ROLES = ["finding", "position", "premise", "method_or_object", "example"];
  const DIAGNOSTIC_GAPS = ["unsupported_component", "scope", "causality", "certainty", "magnitude", "comparison"];
  const pairDiagnostics = pair => {
    const decision = pair.decision || {}, result = outcome(pair);
    if (!["supports", "partial", "contradicts"].includes(result) || decision.diagnostics_status === "invalid") return {};
    const role = DIAGNOSTIC_ROLES.includes(decision.citation_role) ? t(`diag.role.${decision.citation_role}`) : "";
    const gapList = result === "partial" && Array.isArray(decision.discrepancies)
      // An overclaim rules out an unsupported component; the recorded label stays in the data.
      ? decision.discrepancies.filter(value => DIAGNOSTIC_GAPS.includes(value) && !(value === "unsupported_component" && decision.overclaim === true)).map(value => t(`diag.gap.${value}`)) : [];
    return {role, gaps: gapList.join(" · "), gapList};
  };
  const pairDiagnosticLine = pair => {
    const {role, gaps} = pairDiagnostics(pair), text = outcome(pair) === "partial" ? gaps : role;
    return text ? el("div", {class: "cv-table-secondary"}, text) : null;
  };
  // The projection decides which retraction belongs to the cited work (identifier_mismatch: the other work's).
  const citedWorkRetracted = item => (item || {}).cited_work_retracted === true;
  const hardSource = item => {
    const resolve = (item || {}).resolve || {};
    const concern = (item || {}).bibliographic_concern || {};
    return ["reference_refuted", "high_fabrication_suspicion"].includes(concern.level)
      || ["not_found", "identifier_mismatch", "suspected_fabricated"].includes(resolve.status)
      || resolve.reference_status_tag === "suspected_fabricated"
      || citedWorkRetracted(item);
  };
  const bibliographicConcern = item => (item || {}).bibliographic_concern || {};
  const bibliographicReviewLabels = item => Array.isArray((item || {}).bibliographic_review_labels) ? item.bibliographic_review_labels : [];
  const reviewLabelBadges = item => add(
    el("span", {class: "cv-review-label-badges"}),
    bibliographicReviewLabels(item).map(label => badge(label.code)),
  );
  const venueNotice = item => {
    const notice = (item || {}).resolve?.venue_notice;
    if (!notice || notice.status !== "no_match_in_consulted_proceedings") return null;
    const consulted = notice.consulted_catalog || {}, documented = notice.documented_publication || {};
    const validLink = value => typeof value === "string" && /^https:\/\/[^\s]+$/i.test(value);
    if (!validLink(consulted.url) || !validLink(documented.url) || !consulted.venue || !documented.venue
      || !Number.isInteger(consulted.year) || !Number.isInteger(documented.year)
      || !["main_conference", "datasets_and_benchmarks"].includes(documented.track)) return null;
    return {consulted, documented};
  };
  const venueNoticeBadge = item => venueNotice(item) ? badge("venue_discrepancy") : null;
  const publishedEdition = item => {
    const resolve = (item || {}).resolve || {}, observation = resolve.published_edition_observation;
    if (!observation || observation.version !== 2 || observation.status !== "published_edition_documented"
      || resolve.status !== "resolved" || resolve.retracted === true) return null;
    const identity = observation.selected_identity || {}, selected = resolve.selected_metadata_receipt;
    if (identity.scheme !== "doi" || !/^10\.48550\/arxiv\.\d{4}\.\d{4,5}$/.test(identity.value || "")
      || String((resolve.resolved_identifier || {}).value || "").toLowerCase() !== identity.value) return null;
    const publication = observation.publication || {}, cited = observation.cited || {}, sources = observation.sources;
    const linkedPdf = observation.binding_basis === "publisher_linked_pdf_alternate_title";
    const bindingMarker = (resolve.resolved_identifier || {}).validated_via;
    if (!publication.venue || !Number.isInteger(publication.year)
      || !cited.venue || !Number.isInteger(cited.year) || !Array.isArray(sources) || sources.length !== (linkedPdf ? 3 : 2)
      || !sources[0] || !sources[1]
      || sources[0].role !== "preprint_registration" || sources[1].role !== "publisher_record"
      || (!linkedPdf && observation.binding_basis !== "primary_title_complete_byline_and_shared_research_content")
      || (linkedPdf && bindingMarker !== "datacite:publisher_linked_pdf_relation")
      || (!linkedPdf && bindingMarker === "datacite:publisher_linked_pdf_relation")
      || (linkedPdf && (!sources[2] || sources[2].role !== "publisher_pdf"))) return null;
    if (selected == null) {
      const marker = resolve.resolved_identifier || {};
      if (resolve.via !== "datacite" || marker.type !== "doi"
        || marker.validated_via !== (linkedPdf ? "datacite:publisher_linked_pdf_relation" : "datacite:native_doi_metadata")
        || !Array.isArray(resolve.attempts)) return null;
      // The projection verifies the original bodies. Keep this display tied to
      // the current native proof, without inventing a selected-metadata receipt.
      const proofs = new Map();
      for (const attempt of resolve.attempts) {
        const proof = attempt?._datacite_native_doi_proof;
        if (!proof || String(proof.requested_doi || "").toLowerCase() !== identity.value) continue;
        if (attempt.via !== "identifier_validation:datacite" || attempt.status !== "resolved"
          || attempt.identifier_type !== "doi" || String(attempt.identifier_value || "").toLowerCase() !== identity.value
          || proof.version !== 1 || proof.http_status !== 200 || typeof proof.requested_doi !== "string"
          || !/^10\.48550\/arxiv\.\d{4}\.\d{4,5}$/i.test(proof.requested_doi)
          || proof.request_url !== `https://api.datacite.org/dois/${proof.requested_doi}`
          || typeof proof.response_body !== "string" || !proof.response_body
          || !/^[0-9a-f]{64}$/.test(proof.response_sha256 || "")) return null;
        proofs.set(JSON.stringify([proof.requested_doi, proof.request_url, proof.response_sha256, proof.response_body]), proof);
      }
      if (proofs.size !== 1) return null;
      const proof = proofs.values().next().value, registration = sources[0];
      if (registration.request_url !== proof.request_url || registration.http_status !== proof.http_status
        || registration.complete !== true || registration.body_sha256 !== proof.response_sha256
        || registration.final_url != null && registration.final_url !== registration.request_url) return null;
    } else if ((selected.record_identity || {}).value !== identity.value
      || sources[0].request_url !== `https://api.datacite.org/dois/${identity.value}`) return null;
    const publisherSource = sources[1];
    const pmlrUrl = /^https:\/\/proceedings\.mlr\.press\/v[1-9]\d*\/[a-z0-9]+\.html$/.test(publication.url || "");
    const neuripsUrl = /^https:\/\/proceedings\.neurips\.cc\/(?:paper|paper_files\/paper)\/\d{4}\/hash\/[0-9a-f]{32}-Abstract\.html$/i.test(publication.url || "");
    const openreview = /^https:\/\/openreview\.net\/forum\?id=([A-Za-z0-9_-]+)$/.exec(publication.url || "");
    if (pmlrUrl || neuripsUrl) {
      if (!Number.isInteger(publication.volume) || publication.volume < 1
        || typeof publication.pages !== "string" || !/^\d+[-–]\d+$/.test(publication.pages)
        || publisherSource.request_url !== publication.url) return null;
      if (neuripsUrl && (publication.venue !== "Advances in Neural Information Processing Systems"
        || publisherSource.final_url !== publication.url)) return null;
    } else if (openreview) {
      if (publication.volume !== null || publication.pages !== null) return null;
      try {
        const api = new URL(publisherSource.request_url);
        const directNote = api.pathname === "/notes" && api.searchParams.getAll("id").length === 1
          && api.searchParams.get("id") === openreview[1] && [...api.searchParams.keys()].length === 1;
        const searchNotes = api.pathname === "/notes/search" && api.searchParams.getAll("term").length === 1
          && !!api.searchParams.get("term")?.trim()
          && api.searchParams.getAll("source").length === 1 && api.searchParams.get("source") === "forum";
        if (api.protocol !== "https:" || api.host !== "api.openreview.net" || api.username || api.password || api.hash
          || !(directNote || searchNotes)) return null;
      } catch (_) {
        return null;
      }
    } else return null;
    if (publisherSource.final_url != null && publisherSource.final_url !== publisherSource.request_url) return null;
    if (linkedPdf) {
      const pdfSource = sources[2];
      const route = /^https:\/\/proceedings\.neurips\.cc\/paper_files\/paper\/(\d{4})\/file\/([0-9a-f]{32})-Paper\.pdf$/i.exec(pdfSource.request_url || "");
      const page = /^https:\/\/proceedings\.neurips\.cc\/(?:paper|paper_files\/paper)\/(\d{4})\/hash\/([0-9a-f]{32})-Abstract\.html$/i.exec(publication.url || "");
      if (!neuripsUrl || !route || !page || route[1] !== page[1]
        || route[2].toLowerCase() !== page[2].toLowerCase() || pdfSource.http_status !== 200
        || pdfSource.complete !== true || !/^[0-9a-f]{64}$/.test(pdfSource.body_sha256 || "")
        || pdfSource.final_url !== pdfSource.request_url) return null;
    }
    return {...observation, binding_basis: observation.binding_basis};
  };
  const publishedEditionLabel = item => {
    if (!publishedEdition(item)) return null;
    const contrast = item.published_edition_data_contrast === true;
    return contrast
      ? el("span", {class: "cv-publication-data-contrast"}, t("heading.published_edition_contrast"))
      : el("span", {class: "cv-publication-observation"}, t("heading.published_edition"));
  };
  const corroboratedEditionBylineBadge = resolve => {
    const notice = corroboratedEditionBylineNotice(resolve);
    if (!notice) return null;
    if (notice.disjoint) return badge("authors_disjoint_on_declared_doi");
    if (notice.terminal) return badge("terminal_author_omission");
    return badge(notice.shorter ? "shorter_cited_byline" : "corroborated_edition_author_omission");
  };
  const verdictNotes = item => ((item.bibliographic_verdict || {}).findings || []).map(({code: key, params = {}}) => typeof loc().messages[`verdict.finding.${key}`] !== "string" ? status(key)
    : t(`verdict.finding.${key}`, {...Object.fromEntries(Object.entries(params).map(([name, value]) => [name, [value].flat().join(", ")])), field: loc().messages[`verdict.field.${params.field}`] ?? params.field}));
  const verdictBadge = item => {
    const verdict = item.bibliographic_verdict || {}, known = typeof loc().messages[`verdict.${verdict.code}`] === "string" && [0, 1, 2, 3, 4, 5].includes(verdict.level);
    return el("span", {class: `cv-badge cv-bib-verdict cv-bib-verdict-${known ? verdict.level : 0}${known && verdict.code === "verified_minor_error" ? " cv-bib-verdict-minor" : ""}`, title: verdictNotes(item).join("\n") || null}, t(`verdict.${known ? verdict.code : "not_verified"}`));
  };
  const sourceClaimCount = item => (item.claim_ids || []).length
    ? String(item.claim_ids.length)
    : add(el("span", {class: "cv-source-usage"}), el("span", {}, "0"), badge(sourceUsage(item)));
  const reviewLabelText = label => {
    const providers = (label.providers || []).join(", ") || t("value.not_recorded");
    if (label.code === "incomplete_bibliographic_source") {
      return t("review_label.incomplete_bibliographic_source_copy", {
        label: status(label.code),
      });
    }
    if (label.code === "no_compatible_article_at_cited_coordinates") {
      return t("review_label.coordinate_copy", {
        label: status(label.code),
        resolver: status(((label.lookup || {}).resolver)),
        providers,
      });
    }
    if (label.code === "cited_pages_inside_other_work") {
      return t("review_label.cited_pages_inside_other_work_copy", {label: status(label.code), providers});
    }
    if (label.code === "author_list_discrepancy") {
      return t("review_label.author_list_discrepancy_copy", {
        label: status(label.code),
        provider: status(label.provider),
        authors: (label.missing_cited_authors || []).join(", ") || t("value.not_recorded"),
      });
    }
    if (label.code === "hard_identifier_error") {
      const findings = (label.identifier_findings || []).map(finding => {
        const details = [t("review_label.identifier_field_value", {
          field: status(finding.field),
          cited_value: finding.cited_value,
          kind: status(finding.kind),
        })];
        if (finding.observed_value !== null && finding.observed_value !== undefined) {
          details.push(t("review_label.identifier_observed", {value: finding.observed_value}));
        }
        if (finding.source) details.push(t("review_label.identifier_source", {source: finding.source}));
        if (finding.basis) details.push(t("review_label.identifier_basis", {basis: finding.basis}));
        return details.join(" · ");
      }).join("; ") || t("value.not_recorded");
      return t("review_label.hard_identifier_error_copy", {
        label: status(label.code),
        findings,
      });
    }
    return t("review_label.completed_searches_copy", {
      label: status(label.code),
      providers,
    });
  };
  const bibliographicConcernText = item => {
    const concern = bibliographicConcern(item);
    if (concern.basis === "positive_refutation") {
      return t("attention.reference_refuted_copy", {
        resolver: status(concern.resolver),
        coordinates: concern.cited_coordinates || t("value.not_recorded"),
        work: concern.observed_work || t("value.not_recorded"),
      });
    }
    if (concern.basis === "complete_issue_absence_with_incomplete_identity_checks") {
      return t("attention.elevated_issue_absence_incomplete_checks_copy", {
        resolver: status(concern.resolver),
        coordinates: concern.cited_coordinates || t("value.not_recorded"),
      });
    }
    if (concern.refutation_kind === "absent_from_complete_issue") {
      return t("attention.refutation_complete_issue_copy", {
        resolver: status(concern.resolver),
        coordinates: concern.cited_coordinates || t("value.not_recorded"),
      });
    }
    if (concern.refutation_kind === "identifier_not_found") {
      return t("attention.refutation_identifier_not_found_copy", {
        resolver: status(concern.resolver),
        identifier: concern.cited_coordinates || t("value.not_recorded"),
      });
    }
    if (concern.refutation_kind === "identifier_targets_other_work") {
      return t("attention.refutation_identifier_other_work_copy", {
        resolver: status(concern.resolver),
        identifier: concern.cited_coordinates || t("value.not_recorded"),
        work: concern.observed_work || t("value.not_recorded"),
      });
    }
    if (concern.basis === "documented_refutation") {
      return t("attention.documented_refutation_copy", {
        resolver: status(concern.resolver),
        cited: concern.cited_coordinates || t("value.not_recorded"),
      });
    }
    if (concern.basis === "complete_year_inventory_absence") {
      const providers = (concern.providers || []).map(status).join(", ") || t("value.not_recorded");
      return t("attention.year_inventory_absence_copy", {
        resolver: status(concern.resolver),
        providers,
        journal: concern.journal || t("value.not_recorded"),
      });
    }
    return concern.conclusion || t("attention.high_suspicion_fallback");
  };
  const provenance = () => {
    const data = state.projection.remediation || {};
    const interventions = data.interventions || [];
    const lineage = data.child_run;
    const body = document.createDocumentFragment();
    body.append(structured("heading.provenance_summary", state.render_metadata));
    if (interventions.length) {
      const list = el("ul", {class: "cv-remediation-interventions"});
      interventions.forEach(item => {
        const missing = t("value.not_recorded");
        list.append(add(el("li"),
          el("span", {}, t("remediation.intervention", {kind: t(`remediation.kind.${item.kind}`), effect: t(`remediation.effect.${item.effect}`), admission: item.admission_classification ? t(`remediation.admission.${item.admission_classification}`) : missing, action: item.action || missing, applied: item.applied_at || missing})),
          el("small", {class: "cv-remediation-binding"}, t("remediation.intervention_binding", {task: item.task_id, answer: item.answer_id, claim: item.claim_id || missing, reference: item.ref_id || missing, source: item.source_id || missing}))
        ));
      });
      body.append(section("heading.remediation_interventions", list));
    }
    if (lineage) {
      const values = [["field.run_origin", lineage.run_origin], ["field.parent_run", lineage.parent_run_id]];
      if (lineage.provenance) values.push(["field.remediation_provenance", t("remediation.provenance_recorded")]);
      body.append(detailCard("heading.remediation_lineage", values));
    }
    return body;
  };
  const overview = () => {
    const data = state.projection.overview || {}, counts = pairCounts(data), assessment = data.assessment || {}, assessmentCode = assessmentState(data);
    const hero = el("section", {class: "cv-hero", "data-assessment": assessmentCode});
    const left = add(el("div"), el("p", {class: "cv-eyebrow"}, t("eyebrow.run_result")), el("h2", {class: "cv-hero-title"}, t("heading.overall_result")), el("p", {class: "cv-hero-copy"}, t("summary.run_narrative", {claims: data.claims_total || 0, pairs: data.pairs_total || 0, references: data.references_total || 0})), el("p", {class: "cv-hero-copy"}, t("summary.hero_claims", {positive: data.claims_with_crediting_support || 0, total: data.claims_total || 0})));
    const bar = el("div", {class: "cv-pair-bar", "aria-label": t("heading.outcomes")});
    const legend = el("div", {class: "cv-legend"});
    outcomeKinds.forEach(kind => { const count = Number(counts[kind] || 0); if (!count) return; bar.append(el("span", {class: classFor(kind), style: `flex:${count}`})); legend.append(add(el("span", {class: "cv-legend-item"}), reportGlyph(outcomeStyles[kind]), textNode(`${count} ${t(outcomeSummaryKey(kind))}`))); });
    left.append(bar, legend);
    const assessmentCounts = [
      [assessment.hard_findings, "assessment.hard_findings"],
      [assessment.review_findings, "assessment.review_findings"],
      [assessment.minor_findings, "assessment.minor_findings"],
      [assessment.technical_findings, "assessment.technical_findings"],
    ].filter(([value]) => Number(value || 0) > 0);
    const assessmentDetails = el("div", {class: "cv-assessment-counts"});
    assessmentCounts.forEach(([value, key]) => assessmentDetails.append(add(el("div"), el("strong", {}, value), el("span", {}, t(key)))));
    if (!assessmentCounts.length) assessmentDetails.append(el("p", {class: "cv-assessment-clear"}, t("assessment.no_material_findings")));
    const copyKey = assessmentCode === "red"
      ? assessmentCopyKey(assessment)
      : `assessment.${assessmentCode}.copy`;
    const verdictTitle = el("h3", {class: "cv-assessment-title"}, t(`assessment.${assessmentCode}.title`));
    sectionIcon(verdictTitle, {green: "check", yellow: "alert", red: "glyph-stop", grey: "search"}[assessmentCode]);
    const right = add(el("div", {class: `cv-hero-assessment cv-assessment-${assessmentCode}`}), el("p", {class: "cv-assessment-label"}, t("summary.assessment_label")), verdictTitle, el("p", {class: "cv-assessment-copy"}, t(copyKey)), assessmentDetails);
    [[linkNotes, "assessment.to_check"], [openNotes, "assessment.open"]].forEach(([notes, key]) => {
      const items = countedNotes(notes(assessment, data));
      if (items) assessmentDetails.before(el("p", {class: "cv-assessment-copy cv-assessment-open"}, t(key, {items})));
    });
    hero.append(left, right);
    const findings = el("div", {class: "cv-metric-grid"});
    outcomeKinds.filter(kind => kind !== "supports_unconfirmed" || counts[kind]).forEach(kind => findings.append(metricCard(counts[kind] || 0, outcomeSummaryKey(kind), kind, {view: "pairs", params: {outcome: kind}})));
    const identities = add(
      el("div", {class: "cv-metric-grid"}),
      metricCard(data.sources_identity_confirmed || 0, "summary.sources_confirmed", "supports", {view: "sources", params: {identity: "confirmed"}}),
      metricCard(data.sources_identity_not_automatically_confirmed || 0, "summary.sources_unconfirmed", "neutral", {view: "sources", params: {identity: "not_confirmed"}}),
      metricCard(data.sources_suspected_fabricated || 0, "summary.sources_fabricated", "contradicts", {view: "sources", params: {concern: "strong"}}),
      metricCard(data.sources_retracted || 0, "summary.sources_retracted", "contradicts", {view: "sources", params: {identity: "retracted"}}),
      metricCard(data.sources_retraction_unchecked || 0, "summary.sources_retraction_unchecked", "partial", {view: "sources", params: {identity: "retraction_unchecked"}}),
      metricCard(data.sources_elevated_bibliographic_suspicion || 0, "summary.sources_elevated_suspicion", "partial", {view: "sources", params: {concern: "elevated_bibliographic_suspicion"}}),
      metricCard(data.orphan_citations || 0, "summary.orphan_citations", "contradicts", {view: "claims", params: {issue: "orphan"}}),
    );
    const coverage = add(
      el("div", {class: "cv-metric-grid"}),
      metricCard(`${data.pairs_completed || 0}/${data.pairs_total || 0}`, "summary.pairs_completed", "neutral", {view: "pairs", params: {completion: "completed"}}),
      metricCard(`${data.references_cited || 0}/${data.references_total || 0}`, "summary.references_cited", "neutral", {view: "sources", params: {usage: "cited"}}),
      metricCard(data.sources_completed_search_review || 0, "summary.sources_completed_search_review", "neutral", {view: "sources", params: {review: "not_found_after_completed_searches"}}),
      metricCard(data.sources_coordinate_lookup_review || 0, "summary.sources_coordinate_lookup_review", "neutral", {view: "sources", params: {review: "no_compatible_article_at_cited_coordinates"}}),
      metricCard(data.sources_incomplete_bibliographic_source || 0, "summary.sources_incomplete_bibliographic_source", "unresolved", {view: "sources", params: {review: "incomplete_bibliographic_source"}}),
      metricCard(data.sources_hard_identifier_error || 0, "summary.sources_hard_identifier_error", "unresolved", {view: "sources", params: {review: "hard_identifier_error"}}),
    );
    const review = el("div", {class: "cv-triage"});
    const attention = state.projection.attention || [];
    attention.filter(item => item.entity === "pair").forEach(item => {
      const claim = claimById.get(item.claim_id);
      const candidates = (byClaim.get(item.claim_id) || []).filter(value => value.ref_id === item.ref_id && (item.scope == null || value.scope === item.scope));
      const pair = candidates.length === 1 ? candidates[0] : null, type = pair ? outcome(pair) : item.reason;
      const button = el("button", {type: "button", class: `cv-triage-row ${["unresolved", "no_outcome"].includes(type) ? "cv-purple" : type === "contradicts" ? "cv-negative" : ""}`});
      button.append(el("span", {class: "cv-triage-title"}, [item.claim_display_id,item.source_display_id,status(outcomeKey(pair, type))].filter(Boolean).join(" · ")), el("span", {class: "cv-triage-copy"}, excerpt(claimText(claim))), el("span", {class: "cv-triage-source"}, t("attention.source_prefix", {source: item.source_display_citation || item.source_display_id || ""})), el("span", {class: "cv-triage-source"}, attentionText(item)));
      button.addEventListener("click", () => pair ? showPair(pair, button) : showClaim(claim, button)); review.append(button);
    });
    const citationsToReview = attention.filter(item => item.entity === "citation");
    citationsToReview.forEach(item => {
      const claim = claimById.get(item.claim_id), citation = item.citation || {};
      const ambiguous = item.reason === "ambiguous";
      const button = el("button", {type: "button", class: `cv-triage-row ${ambiguous ? "cv-purple" : "cv-negative"}`});
      button.append(el("span", {class: "cv-triage-title"}, t(ambiguous ? "attention.ambiguous_title" : "attention.orphan_title")), el("span", {class: "cv-triage-copy"}, excerpt(claimText(claim))), el("span", {class: "cv-triage-source"}, t(ambiguous ? "attention.ambiguous_copy" : "attention.orphan_copy", {citation: orphanCitationLabel(citation)})));
      button.addEventListener("click", () => showClaim(claim, button)); review.append(button);
    });
    const correctionAttention = attention.filter(item => item.entity === "source_correction");
    correctionAttention.forEach(item => {
      const occurrence = item.occurrence || {};
      review.append(add(el("div", {class: "cv-triage-row cv-purple"}),
        el("span", {class: "cv-triage-title"}, t("attention.ambiguous_title")),
        el("span", {class: "cv-triage-copy"}, t("attention.correction_role", {role: status(occurrence.role)})),
        el("span", {class: "cv-triage-source"}, t("attention.ambiguous_copy", {citation: citationMarker(occurrence)}))));
    });
    const sourceAttention = attention.filter(item => item.entity === "source");
    const attentionSources = [...new Map(sourceAttention.map(item => {
      const sourceItem = sourceById.get(item.ref_id);
      return sourceItem ? [sourceItem.reference.id, sourceItem] : null;
    }).filter(Boolean)).values()];
    const seriousSources = attentionSources.filter(hardSource);
    seriousSources.forEach(item => {
      const button = el("button", {type: "button", class: "cv-triage-row cv-negative"}), resolve = item.resolve || {}, concern = bibliographicConcern(item);
      const identity = concern.level || (citedWorkRetracted(item) ? "retracted" : resolve.reference_status_tag === "suspected_fabricated" ? "suspected_fabricated" : resolve.status);
      const titleKey = concern.level === "reference_refuted" ? "attention.reference_refuted_title" : concern.level === "high_fabrication_suspicion" ? "attention.high_suspicion_title" : "attention.serious_source_title";
      const copy = concern.level ? bibliographicConcernText(item) : t("attention.serious_source_copy", {status: status(identity)});
      button.append(el("span", {class: "cv-triage-title"}, t(titleKey, {source: sourceLabel(item)})), badge(identity), el("span", {class: "cv-triage-copy"}, copy));
      button.addEventListener("click", () => showSource(item, button)); review.append(button);
    });
    const elevatedSources = attentionSources.filter(item => bibliographicConcern(item).level === "elevated_bibliographic_suspicion");
    elevatedSources.forEach(item => {
      const button = el("button", {type: "button", class: "cv-triage-row cv-elevated"});
      button.append(el("span", {class: "cv-triage-title"}, t("attention.elevated_suspicion_title", {source: sourceLabel(item)})), badge("elevated_bibliographic_suspicion"));
      if (bibliographicReviewLabels(item).length) button.append(reviewLabelBadges(item));
      button.append(el("span", {class: "cv-triage-copy"}, [bibliographicConcernText(item), ...bibliographicReviewLabels(item).map(reviewLabelText)].join(" ")));
      button.addEventListener("click", () => showSource(item, button)); review.append(button);
    });
    const reviewSources = attentionSources.filter(item => !hardSource(item) && bibliographicConcern(item).level !== "elevated_bibliographic_suspicion" && bibliographicReviewLabels(item).length);
    reviewSources.forEach(item => {
      const button = el("button", {type: "button", class: "cv-triage-row cv-purple"});
      button.append(el("span", {class: "cv-triage-title"}, t("attention.bibliographic_review_title", {source: sourceLabel(item)})), reviewLabelBadges(item), el("span", {class: "cv-triage-copy"}, bibliographicReviewLabels(item).map(reviewLabelText).join(" ")));
      button.addEventListener("click", () => showSource(item, button)); review.append(button);
    });
    const sources = attentionSources.filter(item => {
      return !hardSource(item) && bibliographicConcern(item).level !== "elevated_bibliographic_suspicion" && !bibliographicReviewLabels(item).length;
    });
    if (sources.length) {
      const links = el("div", {class: "cv-triage-links"});
      sources.forEach(sourceItem => {
        const button = el("button", {type: "button"}, sourceLabel(sourceItem));
        button.addEventListener("click", () => showSource(sourceItem, button)); links.append(button);
      });
      review.append(add(
        el("div", {class: "cv-triage-row"}),
        el("span", {class: "cv-triage-title"}, t("attention.unconfirmed_title", {count: sources.length})),
        links,
        el("span", {class: "cv-triage-source"}, t("attention.unconfirmed_copy")),
      ));
    }
    const tables = state.projection.table_only_citations || [];
    if (tables.length) {
      const links = el("div", {class: "cv-triage-links"});
      tables.forEach(tableItem => {
        const item = sourceById.get(tableItem.ref_id), button = el("button", {type: "button"}, `${tableItem.source_display_id || ""} ${tableItem.source_display_citation || ""}`.trim());
        if (item) button.addEventListener("click", () => showSource(item, button)); links.append(button);
      });
      review.append(add(
        el("div", {class: "cv-triage-row"}),
        el("span", {class: "cv-triage-title"}, t("attention.table_only_title", {count: tables.length})),
        links,
        el("span", {class: "cv-triage-source"}, t("attention.table_only_copy")),
      ));
    }
    if (!review.childElementCount) review.append(card(el("p", {}, t("empty.no_attention"))));
    const reviewCount = attention.filter(item => item.entity === "pair").length + citationsToReview.length + correctionAttention.length + sourceAttention.length + tables.length;
    const retracted = (state.projection.sources || []).filter(citedWorkRetracted);
    const registryUnavailable = Number(data.sources_retraction_registry_unavailable || 0);
    const possibleCitations = data.possible_citations || [];
    const aloneModel = (state.projection.models || {}).only_model_answering;
    const aloneModelNote = aloneModel ? card(el("p", {class: "cv-triage-source", role: "note"}, t("summary.only_model_answering", {model: aloneModel.model, silent: aloneModel.silent.join(", ")}))) : null;
    const possibleCitationsNote = possibleCitations.length ? card(
      el("p", {class: "cv-triage-source", role: "note"}, t("summary.possible_citations", {count: possibleCitations.length})),
      add(el("ul"), possibleCitations.slice(0, 20).map(place => el("li", {}, `“${place}”`))),
      possibleCitations.length > 20 ? el("p", {class: "cv-triage-source"}, t("summary.possible_citations_more", {count: possibleCitations.length - 20})) : null,
    ) : null;
    const raisedNotRead = data.raised_not_read || [];
    const raisedNotReadNote = raisedNotRead.length ? card(
      el("p", {class: "cv-triage-source", role: "note"}, t("summary.raised_not_read", {count: raisedNotRead.length})),
      add(el("ul"), raisedNotRead.slice(0, 3).map(place => el("li", {}, `“${place}”`))),
      raisedNotRead.length > 3 ? el("p", {class: "cv-triage-source"}, t("summary.possible_citations_more", {count: raisedNotRead.length - 3})) : null,
    ) : null;
    const listNotices = data.reference_list_notices || [];
    const listNoticeText = item => t(`reference_lists.${item.kind}`, {...item, place: item.after ? t("reference_lists.after", {after: item.after}) : ""});
    const listNoticesSection = listNotices.length ? section("heading.reference_lists",
      add(el("ul", {role: "note"}), listNotices.slice(0, 20).map(item => el("li", {}, listNoticeText(item)))),
      listNotices.length > 20 ? el("p", {}, t("summary.possible_citations_more", {count: listNotices.length - 20})) : null,
    ) : null;
    const retractedSection = retracted.length ? countedSection("heading.retracted_sources", retracted.length, retracted.map(item => {
      const button = el("button", {type: "button", class: "cv-triage-row cv-negative"});
      button.append(el("span", {class: "cv-triage-title"}, sourceLabel(item)), badge("retracted"), el("span", {class: "cv-triage-copy"}, t("summary.retracted_sources_copy")));
      button.addEventListener("click", () => showSource(item, button));
      return button;
    })) : null;
    return add(el("div"), listNoticesSection, hero, section("heading.manuscript_findings", findings, identities), section("heading.run_quality", coverage, registryUnavailable ? card(el("p", {class: "cv-triage-source", role: "note"}, t("summary.retraction_registry_unavailable", {count: registryUnavailable}))) : null, aloneModelNote, possibleCitationsNote, raisedNotReadNote), retractedSection, countedSection("heading.needs_review", reviewCount, review));
  };
  const configuration = () => {
    const config = state.projection.configuration || {}, runtime = config.verify_runtime || {}, policy = config.verify_policy || {}, models = (state.projection.models || {}).by_provider_model_role || [];
    const used = models.map(item => `${[item.provider, item.model].filter(Boolean).join(" / ")} · ${status(item.role)}: ${item.attempts || 0}`);
    const configured = (policy.providers || policy.lanes || []).flatMap(item => typeof item === "string" ? [item] : (item.lanes || [item]).map(lane => {
      const name = [item.name || item.provider_id || item.provider, lane.model || lane.model_id].filter(Boolean).join(" / ");
      const roles = [lane.jury1_eligible ? status("jury1") : "", lane.jury2_eligible ? status("jury2") : ""].filter(Boolean);
      return [name, roles.join(" + ")].filter(Boolean).join(" · ");
    })).filter(Boolean);
    const usedModels = new Set(models.map(item => [item.provider, item.model].filter(Boolean).join("/")).filter(Boolean));
    const usedRoles = new Set(models.map(item => item.role).filter(Boolean));
    const jury2Level = policy.jury2_level || runtime.jury2_level;
    const judgeSeparation = jury2Level === "off" ? t("value.jury2_disabled") : usedModels.size === 1 && usedRoles.has("jury1") && usedRoles.has("jury2") ? t("value.same_underlying_model") : t("value.models_may_differ");
    const regime = (state.projection.manuscript || {}).accuracy || runtime.accuracy;
    const credentials = config.credentials || {recorded: false, rows: []};
    const present = credentials.rows.filter(item => item.present_at_start).map(item => item.env_name);
    const credentialOutcome = (channel, item) => `${t(`credential.channel.${channel}`)}: ${t("credential.calls", {success: item.successful_http_responses, calls: item.calls})}; 401 ${item.http_401}, 403 ${item.http_403}, 429 ${item.http_429}, ${t("credential.other", {count: item.other_http_errors})}, ${t("credential.network", {count: item.network_errors})}`;
    const calls = credentials.rows.filter(item => item.used).map(item => {
      const channels = ["resolve", "fetch", "search"].filter(channel => item.by_channel[channel].calls).map(channel => credentialOutcome(channel, item.by_channel[channel]));
      return `${item.provider} / ${item.env_name}: ${channels.join("; ")}${item.warning_code ? ` · ${t("credential.warning")}` : ""}`;
    });
    const credentialValues = credentials.recorded ? [["field.credentials_present", present.length ? present : t("credential.none_present")], ["field.credentials_used", calls.length ? calls : t("credential.none_used")]] : [["field.credentials_present", t("value.not_recorded")], ["field.credentials_used", t("value.not_recorded")]];
    return section("nav.method", add(el("div", {class: "cv-config-grid"}), detailCard("heading.evidence_regime", [["field.evidence_regime", status(regime)], ["field.evidence_regime_detail", regime && loc().messages[`regime.${regime}`] ? t(`regime.${regime}`) : t("value.not_recorded")], ["field.configuration_origin", runtime.accuracy_origin || t("value.not_recorded")]]), detailCard("heading.verification_policy", [["field.context", status(policy.context_mode || runtime.context_mode)], ["field.profile", status(policy.profile || runtime.profile)], ["field.jury2_policy", status(jury2Level)], ["field.reasoning", status(policy.reasoning || runtime.reasoning)]]), detailCard("heading.models_configured", [["field.configured_models", configured.length ? configured : t("value.not_recorded")], ["field.models_used", used.length ? used : t("value.not_recorded")], ["field.judge_separation", judgeSeparation]]), detailCard("heading.credentials", credentialValues)));
  };
  const claims = () => {
    const claimIssue = item => orphanCitations(item).length ? "orphan" : ambiguousCitations(item).length ? "ambiguous" : "";
    const fields = [
      {name: "sources", label: "filter.source_count", get: item => String(item.source_display_ids.length)},
      {name: "issue", label: "filter.issue", get: claimIssue, status: true, options: [{value: "orphan", label: "status.orphan"}, {value: "ambiguous", label: "status.ambiguous"}]},
    ];
    const items = match(state.projection.claims || [], fields);
    return section("heading.claims", filters(state.projection.claims || [], fields), items.length ? table([{label: "column.claim_text", value: item => primary(excerpt(claimText(item)), item.claim.marker_raw)}, {label: "column.sources", value: item => (item.ref_ids || []).map(id => sourceLabel(sourceById.get(id))).join(" · ")}, {label: "column.pair_scopes", value: item => (byClaim.get(item.claim.id) || []).length}, {label: "filter.issue", value: item => orphanCitations(item).length || ambiguousCitations(item).length ? add(el("div", {class: "cv-claim-issue-badges"}), orphanCitations(item).length ? badge("orphan") : null, ambiguousCitations(item).length ? badge("ambiguous") : null) : null}], items, showClaim) : card(el("p", {}, t("empty.no_results"))));
  };
  const sources = () => {
    const fields = [
      {
        name: "identity", label: "filter.identity", get: sourceIdentityStatus, status: true,
        options: [
          {value: "confirmed", label: "summary.sources_confirmed"},
          {value: "not_confirmed", label: "filter.identity_not_confirmed"},
        ],
        matches: (item, selected) => {
          if (selected === "retracted") return citedWorkRetracted(item);
          if (selected === "retraction_unchecked") return (item || {}).retraction_check_missing === true;
          if (selected === "confirmed") return sourceIdentityAutomaticallyConfirmed(item);
          if (selected === "not_confirmed") return !sourceIdentityAutomaticallyConfirmed(item);
          return sourceIdentityStatus(item) === selected;
        },
      },
      {
        name: "verdict", label: "filter.bibliographic_concern", get: () => "", fixed: true,
        options: [{value: "5", label: "verdict.level.5"}, {value: "4", label: "verdict.level.4"}, {value: "3", label: "verdict.level.3"}, {value: "minor", label: "verdict.level.2.minor"}, {value: "2", label: "verdict.level.2"}, {value: "1", label: "verdict.level.1"}, {value: "0", label: "verdict.level.0"}],
        matches: (item, selected) => ((item.bibliographic_verdict || {}).code === "verified_minor_error" ? "minor" : String((item.bibliographic_verdict || {}).level ?? 0)) === selected,
      },
      {
        name: "review", label: "filter.bibliographic_review", get: () => "", fixed: true,
        options: [
          {value: "not_found_after_completed_searches", label: "status.not_found_after_completed_searches"},
          {value: "no_compatible_article_at_cited_coordinates", label: "status.no_compatible_article_at_cited_coordinates"},
          {value: "incomplete_bibliographic_source", label: "status.incomplete_bibliographic_source"},
          {value: "author_list_discrepancy", label: "status.author_list_discrepancy"},
          {value: "cited_pages_inside_other_work", label: "status.cited_pages_inside_other_work"},
          {value: "hard_identifier_error", label: "status.hard_identifier_error"},
        ],
        matches: (item, selected) => bibliographicReviewLabels(item).some(label => label.code === selected),
      },
      {name: "tier", label: "filter.evidence", get: bestTier, status: true},
      {name: "usage", label: "filter.usage", get: sourceUsage, status: true},
    ];
    const items = match(state.projection.sources || [], fields);
    return section("heading.sources", filters(state.projection.sources || [], fields), items.length ? table([{label: "column.bibliography", value: item => primary(sourceTitle(item), `${item.display_id || ""} · ${sourceCitation(item)}`)}, {label: "column.bibliographic_verdict", value: verdictBadge}, {label: "column.bibliographic_review", value: item => add(reviewLabelBadges(item), venueNoticeBadge(item), publishedEditionLabel(item), pmlrAuthorOmissionNotice(item.resolve) ? badge("pmlr_author_omission") : null, corroboratedEditionBylineBadge(item.resolve))}, {label: "column.metadata_integrity", value: item => badge(((item.resolve || {}).bibliographic_integrity || {}).status || "NOT_ASSESSED")}, {label: "column.identity", value: item => add(badge(sourceIdentityStatus(item)), (item.resolve || {}).retracted === true ? badge("retracted") : null)}, {label: "column.text_availability", value: sourceTextAvailabilityBadge}, {label: "column.source_count", value: sourceClaimCount}, {label: "column.pair_scopes", value: item => (bySource.get(item.reference.id) || []).length}], items, showSource) : card(el("p", {}, t("empty.no_results"))));
  };
  const secondhandNote = pair => secondhand.some(row => row.claim_id === pair.claim_id && row.ref_id === pair.ref_id)
    ? el("div", {class: "cv-table-secondary cv-secondhand-note"}, `⚠ ${t("secondhand.warning")}`) : null;
  const secondhandPages = () => {
    const shown = secondhand.filter(row => row.claim_id), refused = secondhand.filter(row => !row.claim_id);
    const page = {label: "secondhand.page", value: secondhandLink}, sourceColumn = {label: "column.source", value: row => sourceLabel(sourceById.get(row.ref_id))};
    return section("nav.secondhand", secondhand.length ? card(el("p", {}, t("secondhand.intro"))) : null,
      shown.length ? table([
        {label: "column.claim_text", value: row => primary(excerpt(claimText(claimById.get(row.claim_id))), row.claim_display_id)}, sourceColumn, page,
        {label: "secondhand.stance", value: row => t(`secondhand.${row.agent_stance}`)},
        {label: "secondhand.quote", value: row => quote(row.quote)},
      ], shown) : null,
      refused.length ? add(card(el("h3", {class: "cv-section-title"}, t("secondhand.refused_title"))), table([
        sourceColumn, page, {label: "secondhand.reason", value: row => t(`secondhand.${row.check}`)},
      ], refused)) : null,
      notSearched.length ? add(card(el("h3", {class: "cv-section-title"}, t("secondhand.not_performed_title")), el("p", {}, t("secondhand.not_performed_note"))), table([
        sourceColumn, {label: "secondhand.reason", value: row => t(`secondhand.not_performed.${row.reason}`) + (row.detail ? ` (${row.detail})` : "")},
      ], notSearched)) : null);
  };
  const pairs = () => {
    const fields = [
      {
        name: "outcome", label: "filter.outcome", get: countedOutcome, status: true,
        matches: (item, selected) => selected === "unresolved" ? ["unresolved", "no_outcome", "non_decidable"].includes(outcome(item)) : countedOutcome(item) === selected,
      },
      {name: "assurance", label: "filter.assurance", get: item => (item.verification || {}).assurance || (item.verification || {}).resolution, status: true},
      {name: "model", label: "filter.model", get: item => modelsFor([item])},
      {name: "completion", label: "filter.completion", get: shownStatus, status: true},
    ];
    const items = match(state.projection.pairs || [], fields);
    return section("heading.pairs", filters(state.projection.pairs || [], fields), items.length ? table([{label: "column.claim_text", value: item => primary(excerpt(claimText(claimById.get(item.claim_id))), sourceLabel(sourceById.get(item.ref_id)))}, {label: "column.outcome", value: item => add(el("div"), outcomeBadge(item, outcome(item)), pairDiagnosticLine(item), el("div", {class: "cv-table-secondary"}, pairVerificationReason(item)), pairArxivVersion(item), secondhandNote(item))}, {label: "column.operational_status", value: item => badge(shownStatus(item))}, {label: "field.verification_basis", value: pairEvidenceCell}, {label: "column.assurance", value: item => primary(status((item.verification || {}).assurance || (item.verification || {}).resolution), rejectedJury2Count(item) ? t("value.jury2_rejections", {count: rejectedJury2Count(item)}) : "")}, {label: "column.model", value: item => modelsFor([item])}], items, showPair) : card(el("p", {}, t("empty.no_results"))));
  };
  const structured = (titleKey, value) => {
    const entries = value && typeof value === "object" ? Object.entries(value) : [];
    const items = el("div", {class: "cv-structured"});
    entries.forEach(([key, item]) => items.append(add(el("article", {class: "cv-structured-item"}), add(el("h3"),icon(key.includes("sha256") ? "shield" : key==="unreadable" ? "warning":"file"),recordName(key)), recordValue(item,key))));
    return section(titleKey, items.childElementCount ? items : card(el("p", {}, t("empty.not_recorded"))));
  };
  const manuscript = () => { const data = state.projection.manuscript || {}; return data.display_title || data.title || data.filename || t("value.untitled_manuscript"); };
  const debugNotice = () => {
    const execution = state.projection.execution || {};
    if (!execution.debug_mode) return null;
    const notice = add(
      el("section", {class: "cv-debug-banner", role: "alert"}),
      el("span", {class: "cv-debug-badge"}, t("execution.debug_badge")),
      add(
        el("div"),
        el("strong", {class: "cv-debug-title"}, t("execution.debug_title")),
        el("p", {class: "cv-debug-copy"}, t("execution.debug_copy")),
      ),
    );
    if ((execution.debug_labels || []).length) notice.lastElementChild.append(el("p", {class: "cv-debug-labels"}, t("execution.debug_labels", {labels: execution.debug_labels.join(" · ")})));
    return notice;
  };
  const outcomeStyles = {
    supports:["check","positive"], supports_unconfirmed:["search","warning"], partial:["partial","warning"], unresolved:["pending","purple"],
    contradicts:["conflict","negative"], related:["link","accent"], off_topic:["divergent","neutral"]
  };
  const metricStyles = {
    sources_confirmed:["check","positive"], sources_unconfirmed:["search","warning"],
    sources_fabricated:["alert","negative"], sources_retracted:["stop","negative"],
    sources_retraction_unchecked:["search","warning"],
    sources_elevated_suspicion:["alert","warning"], orphan_citations:["unlink","negative"],
    pairs_completed:["list","accent"], references_cited:["link","accent"],
    sources_completed_search_review:["search","warning"], sources_coordinate_lookup_review:["pin","warning"],
    sources_incomplete_bibliographic_source:["file","purple"], sources_hard_identifier_error:["alert","negative"]
  };
  function reportGlyph([name,tone]){
    const glyph=el("span",{class:"rd-glyph","aria-hidden":"true"});
    glyph.style.color="var(--cv-"+tone+")";
    glyph.append(svgIcon("glyph-"+name));
    return glyph;
  }
  function styleMetric(node,key){
    const kind=key.replace("summary.outcome_","");
    const style=outcomeStyles[kind] || metricStyles[key.replace("summary.","")];
    if(!style) return;
    const shortLabel={
      "summary.sources_completed_search_review":both("Completed searches without a match","Ricerche concluse senza corrispondenze"),
      "summary.sources_coordinate_lookup_review":both("No match at the cited coordinates","Nessuna corrispondenza alle coordinate citate"),
      "summary.sources_incomplete_bibliographic_source":both("Incomplete references","Citazioni bibliografiche incomplete")
    }[key];
    if(shortLabel){
      node.querySelector("span").textContent=shortLabel;
      node.setAttribute("aria-label",t("action.open_metric",{value:node.querySelector("strong").textContent,label:shortLabel}));
    }
    node.prepend(reportGlyph(style));
    if(outcomeStyles[kind]){
      node.classList.add("rd-outcome");
      node.style.setProperty("--rd-tone","var(--cv-"+style[1]+")");
    }
  }
  function directionGlyph(direction){
    const glyph=el("span",{class:"rd-direction rd-direction-"+direction,"aria-hidden":"true"});
    glyph.append(svgIcon("arrow"));
    return glyph;
  }
  function styleRiskRows(main){
    for(const title of main.querySelectorAll(".cv-triage-title")){
      const row=title.closest(".cv-triage-row");
      const style=row.classList.contains("cv-negative") ? ["alert","negative"] :
        row.classList.contains("cv-purple") ? ["search","purple"] :
        row.classList.contains("cv-elevated") ? ["alert","warning"] : ["file","accent"];
      title.prepend(reportGlyph(style));
      if(row.tagName==="BUTTON"){
        const parts=[...row.children].filter(child=>child!==title).map(child=>child.textContent.trim()).filter(Boolean);
        const copy=el("span",{class:"rd-alert-summary"},parts.join(" · "));
        row.replaceChildren(title,copy);
      }
    }
  }

  function setupFindings(main) {
    if (!main) return;

    const projection = state.projection || {};
    const assessment = ((projection.overview || {}).assessment || {});
    const reasonCodes = Array.isArray(assessment.reason_codes) ? assessment.reason_codes : [];
    const pairs = Array.isArray(projection.pairs) ? projection.pairs : [];
    const claims = Array.isArray(projection.claims) ? projection.claims : [];
    const sources = Array.isArray(projection.sources) ? projection.sources : [];
    const setSupported = new Set(claims.filter(item => (item.aggregate || {}).set_badge === "supports").map(item => item.claim.id));
    // The assessment is computed from one selected verification per claim and source.
    // A report can also contain alternate evidence scopes. Without a selection record
    // the aggregate reason cannot be attributed to a particular scope in those claims.
    const ambiguousClaims = new Set();
    for (const [claimId, rows] of byClaim) {
      const references = rows.map(row => row.ref_id);
      if (new Set(references).size !== references.length) ambiguousClaims.add(claimId);
    }

    const semanticOutcome = pair => (pair.verification || {}).semantic_outcome;
    const resultClass = pair => (pair.verification || {}).result_class;
    const assurance = pair => (pair.verification || {}).assurance;
    const citationsFor = claim => claim.citations || [];
    const isOrphanCitation = citation => citation.ref_id == null && !(citation.candidate_ref_ids || []).length;
    const pairMatches = predicate => pairs.filter(pair => !ambiguousClaims.has(pair.claim_id) && predicate(pair));
    // Mirrors projection_overview._read_only_on_abstract: an outcome the abstract cannot settle.
    const regime = (state.projection.manuscript || {}).accuracy;
    const abstractInconclusive = pair => {
      if (!["abstract_only", "abstract_fallback"].includes(pair.scope)) return false;
      const resolve = (sourceById.get(pair.ref_id) || {}).resolve;
      if (!resolve || typeof resolve !== "object" || resolve.fulltext_exists === false) return false;
      const value = semanticOutcome(pair);
      if (["off_topic", "related", "partial"].includes(value)) return true;
      return regime === "maximum_fallback" && value != null && !["contradicts", "non_decidable"].includes(value);
    };
    const claimRefused = pair => (pair.verification || {}).resolution === "structural_claim_contamination";
    const refusedPair = pair => pair.support_assessability === "source_rejected"
      && !claimRefused(pair) && (pair.verification || {}).resolution !== "fulltext_required_by_regime";
    const settledOutcome = pair => abstractInconclusive(pair) ? undefined : semanticOutcome(pair);
    const claimMatches = predicate => claims.filter(predicate);
    const sourceMatches = predicate => sources.filter(predicate);
    const unsettledSource = source => (source.bibliographic_verdict || {}).level === 0;
    const noLinks = () => ({pairs: [], claims: [], sources: []});
    const reasonLabels = {
      "hard.claim.all_off_topic": ["None of the sources assessed for the flagged claim addresses it.", "Nessuna delle fonti valutate per l’affermazione segnalata ne tratta l’argomento."],
      "review.claim.orphan_citation": ["Citation has no linked bibliography entry.", "La citazione non ha una voce bibliografica collegata."],
      "hard.claim.uncontested_contradiction": ["A source contradicts the claim.", "Una fonte contraddice l’affermazione."],
      "review.claim.non_decidable": ["At least one outcome is non-decidable.", "Almeno un esito non è decidibile."],
      "review.claim.off_topic": ["At least one outcome is off-topic.", "Almeno un esito è fuori tema."],
      "review.claim.partial_support": ["A source supports only part of the claim.", "Una fonte sostiene solo una parte dell’affermazione."],
      "review.claim.related_only": ["Sources are related, but do not support the claim.", "Le fonti sono correlate, ma non sostengono l’affermazione."],
      "review.claim.abstract_basis_inconclusive": ["Inconclusive: only the abstract was read, and the full text may hold the answer.", "Non conclusivo: è stato letto solo l’abstract, e la risposta può essere nel testo integrale."],
      "review.manuscript.low_reference_coverage": ["Too many listed sources are never cited in the text, or their citations were not recognised.", "Troppe fonti dell’elenco non sono mai citate nel testo, oppure le loro citazioni non sono state riconosciute."],
      "review.manuscript.sources_not_identified": ["At least half of the claims could not be judged, mostly because their sources were not identified.", "Almeno metà delle affermazioni non è stata valutata, soprattutto perché le loro fonti non sono state identificate."],
      "review.manuscript.missing_latex_input": ["A LaTeX input file was not found, so part of the manuscript was not read.", "Un file LaTeX incluso non è stato trovato, quindi parte del manoscritto non è stata letta."],
      "minor.claim.partial_support": ["Limited partial support.", "Supporto parziale limitato."],
      "technical.claim.no_semantic_outcome": ["Outcome is missing or unresolved.", "L’esito è mancante o non risolto."],
      "technical.claim.source_unavailable": ["Support not assessable: the source text needed was not available.", "Supporto non valutabile: il testo della fonte necessario non era disponibile."],
      "technical.claim.source_rejected": ["Support not assessable: a source text exists but a check refused it. Open the pair to see why.", "Supporto non valutabile: il testo di una fonte esiste ma un controllo lo ha rifiutato. Aprire la coppia per vedere il motivo."],
      "review.claim.low_reliability_evidence": ["Outcome rests on low-reliability text (preview snippet or externally corroborated text).", "L’esito si basa su un testo poco affidabile (anteprima o testo corroborato esternamente)."],
      "technical.claim.incomplete_pair_coverage": ["Some claim-source pairs are incomplete.", "Alcune coppie affermazione-fonte sono incomplete."],
      "technical.claim.contested_assurance": ["Assurance is contested.", "L’attestazione è contestata."],
      "technical.claim.pertinence_unchecked": ["Pertinence not checked: Jury 2 gave no usable answer.", "Pertinenza non controllata: la giuria 2 non ha dato una risposta utilizzabile."],
      "technical.claim.pertinence_uncertain": ["Pertinence uncertain: Jury 2 was not sure enough.", "Pertinenza incerta: la giuria 2 non era abbastanza sicura."],
      "technical.claim.ambiguous_citation": ["Citation matching is ambiguous.", "L’abbinamento della citazione è ambiguo."],
      "hard.source.not_found": ["Resolver marked the source not found.", "Il resolver ha segnalato la fonte come non trovata."],
      "hard.source.identifier_mismatch": ["The source has an identifier mismatch.", "L’identificatore della fonte non corrisponde."],
      "hard.source.suspected_fabricated": ["Resolver marked the source as suspected fabricated.", "Il resolver ha segnalato la fonte come sospetta fabbricazione."],
      "hard.source.suspected_fabricated_tag": ["Source is tagged as suspected fabricated.", "La fonte è etichettata come sospetta fabbricazione."],
      "hard.source.reference_refuted": ["Registered evidence refutes the reference.", "Le evidenze registrate confutano la referenza."],
      "hard.source.high_fabrication_suspicion": ["High fabrication suspicion is recorded.", "È registrato un sospetto elevato di fabbricazione."],
      "hard.source.serious_bibliographic_error": ["The cited work was never found, or its identifier or details are contradicted.", "L’opera citata non è stata trovata da nessuna parte, oppure il suo identificatore o i suoi dati sono smentiti."],
      "hard.source.retracted": ["Source is recorded as retracted.", "La fonte risulta registrata come ritirata."],
      "review.source.title_flag_warn": ["Title has a warning flag.", "Il titolo ha un’etichetta di avviso."],
      "review.source.author_list_discrepancy": ["A cited author is absent from returned metadata.", "Un autore citato è assente dai metadati restituiti."],
      "review.source.cited_pages_inside_other_work": ["The cited pages fall inside another registered work.", "Le pagine citate cadono all’interno di un’altra opera registrata."],
      "review.source.searched_not_found": ["Completed searches found no matching source.", "Le ricerche completate non hanno trovato una fonte corrispondente."],
      "review.source.user_supplied_not_found_by_program": ["Not found by the program; the text was supplied by the user, who accepted that warning.", "Non trovata dal programma; il testo è stato fornito dall’utente, che ha accettato l’avviso."],
      "review.source.retraction_not_checked": ["The retraction check did not run for this source.", "Il controllo di ritrattazione non è stato eseguito per questa fonte."],
      "review.source.retraction_unverifiable": ["Retraction unverifiable: a record not admitted as the cited work is flagged retracted.", "Ritrattazione non verificabile: un record non ammesso come l’opera citata risulta ritirato."],
      "review.source.foreign_record_retracted": ["The identifier leads to a different work, which is retracted.", "L’identificatore porta a un’opera diversa, che risulta ritirata."],
      "review.source.elevated_bibliographic_suspicion": ["Elevated bibliographic suspicion is recorded.", "È registrato un sospetto bibliografico elevato."]
    };
    const reasonGlyphs = {
      "hard.claim.all_off_topic": "divergent",
      "review.claim.orphan_citation": "unlink",
      "hard.claim.uncontested_contradiction": "conflict",
      "review.claim.non_decidable": "pending",
      "review.claim.off_topic": "divergent",
      "review.claim.partial_support": "partial",
      "review.claim.related_only": "link",
      "review.claim.abstract_basis_inconclusive": "pending",
      "review.manuscript.low_reference_coverage": "list",
      "review.manuscript.missing_latex_input": "list",
      "review.manuscript.sources_not_identified": "search",
      "minor.claim.partial_support": "partial",
      "technical.claim.no_semantic_outcome": "pending",
      "technical.claim.source_unavailable": "file",
      "technical.claim.source_rejected": "file",
      "review.claim.low_reliability_evidence": "alert",
      "technical.claim.incomplete_pair_coverage": "list",
      "technical.claim.contested_assurance": "conflict",
      "technical.claim.pertinence_unchecked": "pending",
      "technical.claim.pertinence_uncertain": "search",
      "technical.claim.ambiguous_citation": "search",
      "hard.source.not_found": "search",
      "hard.source.identifier_mismatch": "conflict",
      "hard.source.suspected_fabricated": "alert",
      "hard.source.suspected_fabricated_tag": "alert",
      "hard.source.reference_refuted": "stop",
      "hard.source.high_fabrication_suspicion": "alert",
      "hard.source.serious_bibliographic_error": "alert",
      "hard.source.retracted": "stop",
      "review.source.title_flag_warn": "alert",
      "review.source.author_list_discrepancy": "file",
      "review.source.cited_pages_inside_other_work": "pin",
      "review.source.searched_not_found": "search",
      "review.source.user_supplied_not_found_by_program": "file",
      "review.source.retraction_not_checked": "search",
      "review.source.retraction_unverifiable": "alert",
      "review.source.foreign_record_retracted": "stop",
      "review.source.elevated_bibliographic_suspicion": "alert"
    };
    const reasonStyle = reason => {
      const severity = reason.split(".")[0];
      const tone = {hard: "negative", review: "warning", minor: "neutral", technical: "purple"}[severity] || "neutral";
      return {severity, tone, glyph: reasonGlyphs[reason] || "alert"};
    };

    const matchesForReason = reason => {
      switch (reason) {
        case "hard.claim.all_off_topic":
          return {pairs: pairMatches(pair => {
            const rows = byClaim.get(pair.claim_id) || [];
            // Hard only with full coverage: every cited source judged off-topic on
            // adequate text (no abstract-only, low-reliability or unassessed read).
            const conclusiveOffTopic = row => settledOutcome(row) === "off_topic"
              && !row.low_reliability_basis && !row.support_assessability;
            return conclusiveOffTopic(pair) && rows.every(conclusiveOffTopic);
          }), claims: [], sources: []};
        case "review.claim.orphan_citation":
          return {pairs: [], claims: claimMatches(claim => citationsFor(claim).some(isOrphanCitation)), sources: []};
        case "hard.claim.uncontested_contradiction":
          return {pairs: pairMatches(pair => semanticOutcome(pair) === "contradicts"
            && !unconfirmedVerdict(pair) && !pair.low_reliability_basis), claims: [], sources: []};
        case "review.claim.off_topic":
          return {pairs: pairMatches(pair => settledOutcome(pair) === "off_topic" && !pair.low_reliability_basis), claims: [], sources: []};
        case "review.claim.related_only":
          return {pairs: pairMatches(pair => {
            const rows = byClaim.get(pair.claim_id) || [];
            return settledOutcome(pair) === "related"
              && !rows.some(row => ["supports", "partial"].includes(settledOutcome(row)));
          }), claims: [], sources: []};
        case "review.claim.non_decidable":
          return {pairs: pairMatches(pair => semanticOutcome(pair) === "non_decidable"), claims: [], sources: []};
        case "review.claim.low_reliability_evidence":
          return {pairs: pairMatches(pair => Boolean(pair.low_reliability_basis)), claims: [], sources: []};
        case "technical.claim.source_unavailable":
          return {pairs: pairMatches(pair => Boolean(pair.support_assessability) && !refusedPair(pair) && !claimRefused(pair)), claims: [], sources: []};
        case "technical.claim.source_rejected":
          return {pairs: pairMatches(refusedPair), claims: [], sources: []};
        case "review.claim.abstract_basis_inconclusive":
          return {pairs: pairMatches(abstractInconclusive), claims: [], sources: []};
        case "review.claim.partial_support":
        case "minor.claim.partial_support":
          return {pairs: pairMatches(pair => {
            // Sources that support the claim together leave nothing to review.
            if (settledOutcome(pair) !== "partial" || setSupported.has(pair.claim_id)) return false;
            if (!reasonCodes.includes("minor.claim.partial_support")) return true;
            // Under the minor-partial policy a claim with an orphan citation remains one to review.
            const claim = claimById.get(pair.claim_id);
            const minor = !claim || !orphanCitations(claim).length;
            return reason === (minor ? "minor.claim.partial_support" : "review.claim.partial_support");
          }), claims: [], sources: []};
        case "technical.claim.no_semantic_outcome":
          return {pairs: pairMatches(pair => claimRefused(pair) || !pair.support_assessability && (semanticOutcome(pair) == null
            || semanticOutcome(pair) === "unresolved" || resultClass(pair) === "unresolved")), claims: claimMatches(claim => !byClaim.get(claim.claim.id)?.length), sources: []};
        case "technical.claim.incomplete_pair_coverage":
          return {pairs: pairMatches(pair => !pair.support_assessability && !pair.verification?.operational_complete), claims: [], sources: []};
        case "technical.claim.contested_assurance":
          return {pairs: pairMatches(pair => assurance(pair) === "contested" && unconfirmedVerdict(pair)), claims: [], sources: []};
        case "technical.claim.pertinence_unchecked":
          return {pairs: pairMatches(pair => assurance(pair) === "pertinence_unchecked"), claims: [], sources: []};
        case "technical.claim.pertinence_uncertain":
          return {pairs: pairMatches(pair => assurance(pair) === "pertinence_uncertain"), claims: [], sources: []};
        case "technical.claim.ambiguous_citation":
          return {pairs: [], claims: claimMatches(claim => citationsFor(claim).some(citation =>
            citation.ambiguous === true || (citation.candidate_ref_ids || []).length > 0)), sources: []};
        case "hard.source.not_found":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.resolve || {}).status === "not_found" && !unsettledSource(source))};
        case "hard.source.identifier_mismatch":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.resolve || {}).status === "identifier_mismatch")};
        case "hard.source.suspected_fabricated":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.resolve || {}).status === "suspected_fabricated")};
        case "hard.source.suspected_fabricated_tag":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.resolve || {}).reference_status_tag === "suspected_fabricated")};
        case "hard.source.reference_refuted":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.bibliographic_concern || {}).level === "reference_refuted")};
        case "hard.source.high_fabrication_suspicion":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.bibliographic_concern || {}).level === "high_fabrication_suspicion")};
        case "hard.source.serious_bibliographic_error":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.bibliographic_verdict || {}).level === 4)};
        case "hard.source.retracted":
          return {pairs: [], claims: [], sources: sourceMatches(citedWorkRetracted)};
        case "review.source.foreign_record_retracted":
          return {pairs: [], claims: [], sources: sourceMatches(source => source.foreign_record_retracted === true)};
        case "review.source.retraction_not_checked":
          return {pairs: [], claims: [], sources: sourceMatches(source => source.retraction_check_expected === true)};
        case "review.source.retraction_unverifiable":
          return {pairs: [], claims: [], sources: sourceMatches(source => source.retraction_unverifiable === true)};
        case "review.source.title_flag_warn":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.resolve || {}).title_flag === "warn")};
        case "review.source.author_list_discrepancy":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.bibliographic_review_labels || [])
            .some(label => label.code === "author_list_discrepancy"))};
        case "review.source.cited_pages_inside_other_work":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.bibliographic_review_labels || [])
            .some(label => label.code === "cited_pages_inside_other_work"))};
        case "review.source.searched_not_found":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.resolve || {}).existence_corroboration === "searched_not_found"
            || ((source.resolve || {}).status === "not_found" && unsettledSource(source)))};
        case "review.source.user_supplied_not_found_by_program":
          return {pairs: [], claims: [], sources: sourceMatches(source => Boolean((source.resolve || {}).user_supplied_not_found_by_program))};
        case "review.source.elevated_bibliographic_suspicion":
          return {pairs: [], claims: [], sources: sourceMatches(source => (source.bibliographic_concern || {}).level === "elevated_bibliographic_suspicion")};
        default:
          return noLinks();
      }
    };

    const addPairLink = (container, pair) => {
      const claim = claimById.get(pair.claim_id);
      const source = sourceById.get(pair.ref_id);
      const label = [claim && claim.display_id, status(outcomeKey(pair, semanticOutcome(pair))), source && source.display_id]
        .filter(Boolean).join(" · ");
      const button = btn(label, both("Open recorded evidence for", "Apri l’evidenza registrata per") + " " + label,
        () => showPair(pair, button), "finding-evidence-link");
      const outcome = semanticOutcome(pair) || "unresolved";
      button.dataset.result = outcome;
      button.replaceChildren(reportGlyph(outcomeStyles[outcome] || ["pending", "purple"]), el("span", {}, label));
      container.append(button);
    };

    const addClaimLink = (container, claim) => {
      const id = claim.display_id || (claim.claim || {}).id;
      const orphanCitation = citationsFor(claim).find(isOrphanCitation);
      const marker = orphanCitation && String(orphanCitation.marker_raw || "").trim();
      const label = [id, marker].filter(Boolean).join(" · ");
      const button = btn(label, both("Open recorded claim details for", "Apri i dettagli registrati dell’affermazione") + " " + label,
        () => showClaim(claim, button), "finding-evidence-link");
      button.dataset.result = orphanCitation ? "orphan" : "linked";
      button.replaceChildren(reportGlyph(orphanCitation ? ["unlink", "negative"] : ["file", "accent"]), el("span", {}, label));
      container.append(button);
    };

    const addSourceLink = (container, source) => {
      const label = [source.display_id, source.display_citation].filter(Boolean).join(" · ");
      const button = btn(label, both("Open registered source details for", "Apri i dettagli registrati della fonte per") + " " + label,
        () => showSource(source, button, true), "finding-evidence-link");
      const resolve = source.resolve || {};
      const result = citedWorkRetracted(source) ? "retracted" : resolve.status || "unresolved";
      const resultStyle = result === "resolved" ? ["check", "positive"]
        : result === "retracted" ? ["stop", "negative"]
        : ["not_found", "identifier_mismatch", "suspected_fabricated"].includes(result) ? ["alert", "negative"]
        : ["search", "warning"];
      button.dataset.result = result;
      button.replaceChildren(reportGlyph(resultStyle), el("span", {}, label));
      container.append(button);
    };

    const overviewRows = main.querySelectorAll(".report-issues .cv-assessment-counts > div[data-kind]");
    overviewRows.forEach(row => {
      if (row.dataset.findingsSetup === "true") return;
      const kind = row.dataset.kind;
      const prefix = {hard_findings: "hard", review_findings: "review", minor_findings: "minor", technical_findings: "technical"}[kind];
      if (!prefix) return;

      const id = `finding-details-${kind}`;
      const titleId = `${id}-title`;
      const panel = el("section", {class: "finding-drilldown", id, role: "region", "aria-labelledby": titleId, hidden: ""});
      panel.append(el("h4", {id: titleId}, both("Reasons", "Motivi")));
      const list = el("ul", {class: "finding-reason-list"});
      const matchingCodes = reasonCodes.filter(reason => reason.startsWith(prefix + "."));
      matchingCodes.forEach(reason => {
        const item = el("li", {class: "finding-reason"});
        const matches = matchesForReason(reason);
        let copy = reasonLabels[reason];
        if (reason === "hard.claim.all_off_topic" && matches.pairs.length === 1) {
          const pair = matches.pairs[0];
          const claim = claimById.get(pair.claim_id)?.display_id;
          const source = sourceById.get(pair.ref_id)?.display_id;
          if (claim && source) copy = [
            `Source ${source} does not address claim ${claim}.`,
            `La fonte ${source} non tratta l’affermazione ${claim}.`
          ];
        } else if (reason === "hard.claim.all_off_topic" && matches.pairs.length > 1) {
          copy = ["For each claim listed below, none of its assessed sources addresses it.",
            "Per ogni affermazione elencata qui sotto, nessuna delle fonti valutate ne tratta l’argomento."];
        }
        const visual = reasonStyle(reason);
        item.dataset.reasonCode=reason;
        item.dataset.severity = visual.severity;
        item.dataset.tone = visual.tone;
        item.style.setProperty("--reason-tone", `var(--cv-${visual.tone})`);
        const heading = el("div", {class: "finding-reason-heading"});
        const copyNode = el("p", {class: "finding-reason-copy"});
        if (copy) copyNode.textContent = both(...copy);
        else copyNode.append(el("code", {}, reason));
        heading.append(reportGlyph([visual.glyph, visual.tone]), copyNode);
        item.append(heading);
        // A source nobody found is only to be checked here, but its advice is the same.
        const advised = reason === "review.source.searched_not_found" ? [reason, "hard.source.not_found"] : [reason];
        item.append(...nextStepLines(nextStepRows().filter(row => advised.includes(row.reason))));
        const links = el("div", {class: "finding-reason-links"});
        const seenPairs = new Set();
        matches.pairs.forEach(pair => {
          const key = `${pair.claim_id}\u0000${pair.ref_id}`;
          if (seenPairs.has(key)) return;
          seenPairs.add(key); addPairLink(links, pair);
        });
        matches.claims.forEach(claim => addClaimLink(links, claim));
        matches.sources.forEach(source => addSourceLink(links, source));
        if (["review.manuscript.low_reference_coverage", "review.manuscript.sources_not_identified"].includes(reason)) {
          const label = both("Open the reference list", "Apri l’elenco delle fonti");
          links.append(btn(label, label, () => navigate("sources"), "finding-evidence-link"));
        }
        if (links.childElementCount) item.append(links);
        else item.append(el("p", {class: "finding-no-link"}, both(
          "No linked evidence is available in the recorded report data.",
          "Nei dati registrati del rapporto non è disponibile un’evidenza collegata."
        )));
        list.append(item);
      });
      if (!matchingCodes.length) list.append(el("li", {class: "finding-no-link"}, t("value.not_recorded")));
      panel.append(list);

      const count = row.querySelector("strong")?.textContent.trim() || "";
      const label = row.querySelector("span:not(.report-icon)")?.textContent.trim() || "";
      const setOpen = open => {
        panel.hidden = !open;
        row.setAttribute("aria-expanded", String(open));
        row.setAttribute("aria-label", `${both(open ? "Hide recorded reasons for" : "Show recorded reasons for", open ? "Nascondi i motivi registrati per" : "Mostra i motivi registrati per")} ${count} ${label}`.trim());
      };
      row.id = id + "-trigger";
      row.setAttribute("role", "button");
      row.setAttribute("tabindex", "0");
      row.setAttribute("aria-controls", id);
      row.setAttribute("aria-expanded", "false");
      row.classList.add("finding-row-trigger");
      const chevron=el("span",{class:"rd-disclosure","aria-hidden":"true"});
      chevron.append(svgIcon("chevron"));
      row.append(chevron);
      setOpen(false);
      row.addEventListener("click", () => setOpen(panel.hidden));
      row.addEventListener("keydown", event => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault(); setOpen(panel.hidden);
      });
      row.after(panel);
      row.dataset.findingsSetup = "true";
    });

    const selectedSource = sourceById.get(readRoute().params.get("ref"));
    const sourceRows = main.querySelectorAll(".rd-source .rd-findings .rd-finding");
    const sourceFindingDetail = (source, reviewLabel) => {
      const reference = source.reference || {};
      const resolve = source.resolve || {};
      const evidence = ((resolve.evidence_profile || {}).resolver_coverage || {});
      const details = el("div", {class: "rd-finding-detail-groups"});
      const groups = new Map();
      const groupLabels = {
        facts: {glyph: "file", tone: "accent", label: ["Bibliographic facts", "Fatti bibliografici"]},
        search: {glyph: "search", tone: "warning", label: ["Search results", "Esiti della ricerca"]},
        trace: {glyph: "list", tone: "neutral", label: ["Technical trace", "Traccia tecnica"]}
      };
      const groupFor = kind => {
        if (!groups.has(kind)) {
          const metadata = groupLabels[kind];
          const section = el("section", {class: "rd-finding-detail-group", "data-detail-group": kind});
          const title = el("h5", {class: "rd-finding-detail-group-title"});
          title.append(reportGlyph([metadata.glyph, metadata.tone]), both(...metadata.label));
          const list = el("dl", {class: "rd-finding-detail-list"});
          section.append(title, list);
          groups.set(kind, {section, list});
        }
        return groups.get(kind).list;
      };
      const appendDetailField = (kind, label, value) => {
        if (value === null || value === undefined || value === "") return;
        const list = groupFor(kind);
        const entry = el("dd");
        if (value instanceof Node) entry.append(value);
        else entry.textContent = String(value);
        list.append(el("dt", {}, label), entry);
      };
      const rawEntry = reference.raw_entry;
      const appendText = (kind, en, it, value) => appendDetailField(kind, both(en, it), value);
      const appendValue = (kind, label, value) => appendDetailField(kind, label, value);
      const code = reviewLabel && reviewLabel.code;
      if (code === "incomplete_bibliographic_source") {
        appendText("facts", "Cited entry", "Voce citata", rawEntry);
        const coordinates = (reference.cited_coordinates || []).map(item => `${status(item.kind)}: ${item.normalized_value}`).join(" · ");
        appendText("facts", "Recorded coordinates", "Coordinate registrate", coordinates);
        appendText("facts", "Missing fields", "Campi mancanti", (reviewLabel.missing_fields || []).join(" · "));
      } else if (code === "not_found_after_completed_searches") {
        appendText("search", "Search providers", "Provider di ricerca", (reviewLabel.providers || []).map(status).join(" · "));
        (resolve.attempts || []).forEach(attempt => {
          const search = attempt.identity_search || {};
          const outcome = [status(attempt.status), attempt.http_status ? `HTTP ${attempt.http_status}` : "",
            search.completion ? status(search.completion) : "", search.outcome ? status(search.outcome) : ""].filter(Boolean).join(" · ");
          appendValue("search", attempt.via ? status(attempt.via) : both("Search attempt", "Tentativo di ricerca"), outcome);
          appendValue("trace", both("Recorded search address", "Indirizzo di ricerca registrato"), attempt.source_url);
        });
      } else if (code === "no_compatible_article_at_cited_coordinates") {
        const lookup = reviewLabel.lookup || {};
        appendText("trace", "Query contract", "Contratto della query", lookup.query_contract);
        appendText("trace", "Resolver", "Resolver", lookup.resolver ? status(lookup.resolver) : null);
        appendText("trace", "Lookup scope", "Ambito della ricerca", lookup.scope);
        (evidence.article_lookups || []).filter(item => !lookup.resolver || item.resolver === lookup.resolver).forEach(item => {
          const outcome = [item.completion ? status(item.completion) : "", item.match_status ? status(item.match_status) : "",
            item.http_status ? `HTTP ${item.http_status}` : ""].filter(Boolean).join(" · ");
          appendValue("search", both("Recorded article lookup", "Ricerca articolo registrata"), outcome);
          appendValue("search", both("Lookup result", "Esito della ricerca"), item.reason);
          appendValue("trace", both("Response address", "Indirizzo della risposta"), item.source_url);
          appendText("trace", "SHA-256", "SHA-256", item.response_sha256);
        });
        const authority = evidence.authority || {};
        appendValue("facts", both("Recorded catalogue title", "Titolo del catalogo registrato"), authority.canonical_title);
        appendValue("facts", both("Catalogue record", "Record del catalogo"), authority.record_id);
        appendText("trace", "Snapshot SHA-256", "SHA-256 dello snapshot", authority.snapshot_sha256);
      }
      if (code === "hard_identifier_error" || code === "author_list_discrepancy" || code === "cited_pages_inside_other_work") {
        appendDetailField("facts", both("Recorded finding", "Rilievo registrato"), reviewLabelText(reviewLabel));
      }
      if (code) appendDetailField("trace", both("Reason code", "Codice motivo"), el("code", {}, code));
      ["facts", "search", "trace"].forEach(kind => {
        const group = groups.get(kind);
        if (group && group.list.childElementCount) details.append(group.section);
      });
      return details;
    };
    sourceRows.forEach((row, index) => {
      if (row.dataset.findingSetup === "true") return;
      const button = el("div", {class: "rd-finding rd-finding-action", role: "button", tabindex: "0"});
      const label = row.querySelector("strong")?.textContent.trim() || "";
      const reviewLabel = (selectedSource?.bibliographic_review_labels || [])[index];
      const registeredCode = reviewLabel?.code;
      const detailId = `rd-finding-detail-${registeredCode || index}`;
      const titleId = `${detailId}-title`;
      const detail = el("section", {class: "rd-finding-detail", id: detailId, role: "region", "aria-labelledby": titleId, hidden: ""});
      const detailTitle = el("h4", {id: titleId, tabindex: "-1"}, both("Recorded detail", "Dettaglio registrato") + (label ? ": " + label : ""));
      detail.append(detailTitle);
      const fields = sourceFindingDetail(selectedSource || {}, reviewLabel || {});
      if (fields.childElementCount) detail.append(fields);
      else detail.append(el("p", {class: "finding-no-link"}, both("No registered detail is available for this finding.", "Non è disponibile un dettaglio registrato per questo rilievo.")));
      const recordLabel = both("Open the complete source record", "Apri la scheda completa della fonte");
      let recordButton;
      recordButton = btn(recordLabel, recordLabel, () => {
        if (!selectedSource) return;
        showSource(selectedSource, recordButton, true);
        const auditDetails = drawer.querySelector(".cv-audit");
        if (auditDetails) {
          auditDetails.open = true;
          auditDetails.querySelector("summary")?.focus({preventScroll: true});
        }
      }, "finding-evidence-link");
      detail.append(recordButton);
      if (registeredCode) button.dataset.reviewCode = registeredCode;
      button.setAttribute("aria-controls", detailId);
      button.setAttribute("aria-expanded", "false");
      button.setAttribute("aria-label", both("Show registered detail for", "Mostra il dettaglio registrato per") + " " + label);
      button.dataset.findingSetup = "true";
      while (row.firstChild) button.append(row.firstChild);
      button.append(directionGlyph("forward"));
      button.addEventListener("click", () => {
        const open = detail.hidden;
        detail.hidden = !open;
        button.setAttribute("aria-expanded", String(open));
        button.setAttribute("aria-label", both(open ? "Hide registered detail for" : "Show registered detail for",
          open ? "Nascondi il dettaglio registrato per" : "Mostra il dettaglio registrato per") + " " + label);
        if (open) detailTitle.focus({preventScroll: true});
      });
      button.addEventListener("keydown", event => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault(); button.click();
      });
      row.replaceWith(button);
      button.after(detail);
    });
  }

  function pairEvidenceCell(pair) {
    const wrap=el("div",{class:"rd-evidence-cell"});
    wrap.append(pair.verification_basis ? badge(pair.verification_basis) : el("span",{},t("value.not_recorded")));
    return wrap;
  }
  function appendFieldComparison(summary, integrity){
    const differences=el("section",{class:"rd-field-differences"});
    const matches=el("dl",{class:"rd-field-matches","aria-label":both("Matching fields","Campi concordanti")});
    for(const [name,field] of Object.entries(integrity.fields || {})){
      const kind=code(field?.status);
      const label=loc().messages["integrity.field."+name] || recordName(name);
      if(["mismatch","identity_conflict","version_difference"].includes(kind)){
        const row=el("div",{class:"rd-field-difference","data-status":kind});
        const severity=kind==="identity_conflict" ? "negative" : "warning";
        const title=el("h4");
        const finding=kind==="mismatch" ? both("Discrepancy","Discordanza") : status(kind);
        const commonLabels={year:both("Year differs","Anno diverso"),pages:both("Page range differs","Pagine diverse")};
        title.append(reportGlyph(["alert",severity]),(kind==="mismatch" && commonLabels[name]) || finding+" · "+label);
        const values=el("dl",{class:"rd-compared-values"});
        const provider=field.provenance?.provider;
        const origin=provider ? (loc().messages["status."+code(provider)] || provider) : both("Selected record","Record identificato");
        values.append(el("dt",{},both("In the manuscript","Nel manoscritto")),el("dd",{},field.cited || t("value.not_recorded")),
          el("dt",{},origin),el("dd",{},field.observed || t("value.not_recorded")));
        row.append(title,values);differences.append(row);
      }else if(["match","consistent"].includes(kind)){
        const row=el("div");
        const value=el("dd");
        const shortValue=field.observed && !["authors","title","venue"].includes(name) && String(field.observed).length<=48;
        value.append(reportGlyph(["check","positive"]),shortValue ? field.observed : both("Matches","Corrisponde"));
        row.append(el("dt",{},label),value);matches.append(row);
      }
    }
    if(differences.childElementCount)summary.append(differences);
    if(matches.childElementCount)summary.append(matches);
    return differences.childElementCount+matches.childElementCount;
  }
  function summarizeSourceDrawer(item){
    const ref=item.reference, resolved=item.resolve || {};
    const integrity=resolved.bibliographic_integrity || {};
    const header=drawer.querySelector(".cv-drawer-header");
    header.querySelector("h2").textContent=sourceTitle(item);
    const byline=el("p",{class:"rd-drawer-byline"},[sourceLabel(item),ref.container].filter(Boolean).join(" · "));
    const summary=el("section",{class:"rd-source-summary"});
    function fact(label,value,tone,glyph){
      const row=el("div",{class:"rd-source-fact"});
      row.append(reportGlyph([glyph,tone]),el("span",{},label),el("strong",{},value));
      row.style.setProperty("--fact-tone","var(--cv-"+tone+")");
      summary.append(row);
    }
    const identity=sourceIdentityStatus(item);
    const idTone=["resolved","identified","operator_attested","operator_attested_reused"].includes(identity) ? "positive" : identity==="identifier_mismatch" ? "negative" : "warning";
    const via=resolved.via || resolved.provider;
    const origin=via && (loc().messages["status."+code(via)] || via);
    fact(both("Source identity","Identità della fonte"),[status(identity),identity==="resolved" && origin,acceptedIdentityWarningText(item),libraryReuseText(operatorAttestationReuseDate(item))].filter(Boolean).join(" · "),
      idTone,idTone==="positive" ? "check":"search");
    const assessed=code(integrity.status || "not_assessed");
    const good=assessed==="consistent" && integrity.complete===true;
    const unknown=["not_assessed","unverified",""].includes(assessed);
    const integrityTone=good ? "positive" : assessed==="identity_conflict" ? "negative" : unknown ? "neutral" : "warning";
    const assessment=good ? both("Consistent","Coerenti") :
      assessed==="consistent" ? both("Partially checked","Controllati in parte") : status(assessed);
    const flags=new Set(bibliographicReviewLabels(item).map(label=>status(label.code)));
    // "Findings" lists what to look at: a tag that only confirms the source is not one.
    for(const flag of [citedWorkRetracted(item) && "retracted",resolved.reference_status_tag,bibliographicConcern(item).level]){
      if(flag && !["none","no_concern","verified","confirmed_by_user_source"].includes(flag))flags.add(flag===resolved.reference_status_tag ? tagStatus(resolved) : status(flag));
    }
    if(flags.size)fact(both("Findings","Rilievi"),[...flags].join(" · "),hardSource(item) ? "negative":"warning","alert");
    const comparisonCount=appendFieldComparison(summary,integrity);
    if(!comparisonCount || !integrity.complete)fact(both("Bibliographic checks","Controlli bibliografici"),
      integrity.complete===false && comparisonCount && assessed==="consistent" ? both("Partially checked","Controllati in parte") : assessment,
      integrityTone,good ? "check":unknown ? "pending":"alert");
    const linked=el("section",{class:"rd-source-claims"});
    const pairs=bySource.get(ref.id) || [];
    linked.append(el("h3",{},both("Claims in the manuscript","Affermazioni del manoscritto")));
    const claimIds=new Set([...(item.claim_ids || []),...pairs.map(pair=>pair.claim_id)]);
    const links = pairs.map(pair => ({claimId:pair.claim_id,pair}));
    const pairedIds = new Set(pairs.map(pair => pair.claim_id));
    for (const claimId of claimIds) if (!pairedIds.has(claimId)) links.push({claimId,pair:null});
    if(!claimIds.size)linked.append(el("p",{},status(sourceUsage(item))));
    for(const {claimId:id,pair} of links){
      const claim=claimById.get(id);
      const row=el("div",{class:"rd-source-claim"});
      row.append(linkedPairOutcome(pair),el("p",{},claim ? claimText(claim) : id));
      if(pair?.verification_basis)row.append(el("small",{},both("Text used","Testo usato")+" · "+status(pair.verification_basis)));
      if (pair && links.some(link => link.claimId === id && link.pair !== pair))
        row.append(el("small",{},t("field.evidence_scope")+" · "+status(pair.scope)));
      if(pair){
        const button=el("button",{type:"button",class:"rd-open-pair"},both("Open verdict and evidence","Apri verdetto e passaggi citati"));
        button.dataset.claim=pair.claim_id;button.dataset.source=pair.ref_id;button.dataset.scope=pair.scope || "";
        button.addEventListener("click",()=>openLinkedPair(pair,button,item));row.append(button);
      }
      linked.append(row);
    }
    const cards = [...drawer.querySelectorAll(":scope > .cv-card")];
    const take = key => cards.find(node => node.querySelector(":scope > h3")?.textContent === t(key));
    const comparison = take("heading.source_comparison");
    const search = take("heading.resolution_search");
    const checks = take("heading.bibliographic_integrity");
    const retrieval = take("heading.source_acquisition");

    function sourceSection(card, label, glyph, tone) {
      const fold = foldDrawerBlock(card,label);
      fold.classList.add("rd-source-audit","rd-method-group");
      fold.firstElementChild.prepend(reportGlyph([glyph,tone]));
      return fold;
    }
    const path = sourceSection(search,both("Search path","Percorso di ricerca"),"search","accent");
    path.classList.add("rd-search-path");
    const attempts = [...(resolved.attempts || []),...(resolved.resolver_attempts || [])];
    search.querySelectorAll(".cv-timeline-item").forEach((row,index)=>{
      if (attempts[index]?.query_display)
        row.append(el("small",{class:"rd-search-query"},attempts[index].query_display));
    });
    if (resolved.reason) search.prepend(el("p",{class:"rd-search-reason"},resolved.reason));

    const acquired = [...comparison.querySelectorAll(".cv-comparison-wide")].find(panel =>
      panel.querySelector("h4")?.textContent === t("heading.acquired_text"));
    if (acquired?.querySelector("dd")) retrieval.prepend(acquired);
    else acquired?.remove();
    path.append(sourceSection(comparison,both("Search input and selected record","Dati cercati e record selezionato"),"file","neutral"));
    const fields = sourceSection(checks,both("Bibliographic checks","Verifica dei dati bibliografici"),"list",integrityTone);
    const fieldBlocks = [...checks.querySelectorAll(":scope > .cv-card")].slice(0,Object.keys(integrity.fields || {}).length);
    const fieldRecords = Object.entries(integrity.fields || {});
    const priority = kind => ["mismatch","identity_conflict","version_difference"].includes(kind) ? 0 :
      ["match","consistent"].includes(kind) ? 1 : 2;
    fieldBlocks.map((block,index)=>({block,field:fieldRecords[index]?.[1]}))
      .sort((a,b)=>priority(code(a.field?.status))-priority(code(b.field?.status)))
      .forEach(({block,field})=>{
        const heading=block.querySelector("h4");
        const kind=code(field?.status), rank=priority(kind);
        if(heading)heading.prepend(reportGlyph(rank===0 ? ["alert",kind==="identity_conflict" ? "negative":"warning"] :
          rank===1 ? ["check","positive"] : ["pending","neutral"]));
        checks.append(block);
      });
    const content = sourceSection(retrieval,both("Text retrieval","Recupero del testo"),"file","accent");
    // The linked claims below already include their verdicts and the actual text used.
    for (const dt of retrieval.querySelectorAll(":scope > dl > dt")) {
      if(dt.textContent === t("field.used_by")) {dt.nextElementSibling?.remove();dt.remove();}
    }
    for (const section of [search,comparison,checks,retrieval]) {
      for (const dt of section.querySelectorAll("dt")) {
        if (dt.nextElementSibling?.textContent===t("value.not_recorded")) {dt.nextElementSibling.remove();dt.remove();}
      }
    }
    const usage=take("filter.usage");
    if (usage) {
      usage.querySelector("h3")?.remove();
      if(!claimIds.size)linked.querySelector(":scope > p")?.remove();
      linked.firstElementChild.after(...usage.children);
      usage.remove();
    }
    header.after(byline,summary,...nextStepLines(nextStepRows().filter(row =>
      row.ref_id === item.reference.id && !row.claim_id)),path,fields,content,linked);
  }
  function semanticBadge(value, name = value){
    const tag=el("span",{class:"cv-badge "+classFor(value)},status(name));
    const styles={
      full_text:["file","positive"],fulltext:["file","positive"],abstract:["partial","warning"],
      full_text_read_in_part:["file","warning"],abstract_only_read_in_part:["partial","warning"],
      resolved:["check","positive"],consistent:["check","positive"],accepted:["check","positive"],
      jury2_passed:["check","positive"],contested:["conflict","warning"],uncertain:["search","warning"],
      pertinence_unchecked:["pending","warning"],pertinence_uncertain:["search","warning"],
      incomplete:["pending","warning"],not_evaluated:["pending","neutral"],non_crediting:["stop","neutral"],
      exhausted:["stop","negative"],orphan:["unlink","negative"],ambiguous:["search","warning"],
      unverified:["search","warning"],no_outcome:["pending","purple"],non_decidable:["pending","purple"],
      retracted:["stop","negative"],suspected_fabricated:["alert","negative"],
      not_found_after_completed_searches:["search","warning"],no_compatible_article_at_cited_coordinates:["pin","warning"],cited_pages_inside_other_work:["pin","warning"],
      incomplete_bibliographic_source:["file","warning"],
      mixed:["check","positive"],not_verified_as_set:["pending","warning"],unread:["unlink","neutral"]
    };
    const style=outcomeStyles[value] || styles[code(value)];
    if(style) {
      tag.classList.add("rd-semantic");
      tag.style.setProperty("--rd-tone","var(--cv-"+style[1]+")");
      tag.prepend(reportGlyph(style));
    }
    return tag;
  }
  function styleSubsections(container,fallback){
    for(const heading of container.querySelectorAll("h3.cv-section-title:not(.with-icon)")){
      const key=Object.keys(loc().messages).find(k=>k.startsWith("heading.") && t(k)===heading.textContent);
      const glyph=({ "heading.evidence_regime":"library", "heading.verification_policy":"settings",
        "heading.models_configured":"jury","heading.credentials":"shield","heading.metadata_integrity":"review-check",
        "heading.pair_result":"review-check","heading.orphan_citations":"warning","heading.ambiguous_citations":"alert",
        "heading.source_acquisition":"library","heading.claim_considered":"file"
      })[key] || fallback;
      sectionIcon(heading,glyph);
    }
  }
  function recordName(key){
    const fields={
      manual_parse_adjudication:["Manual citation review","Revisione manuale delle citazioni"],
      parse_coverage:["Citation coverage","Copertura delle citazioni"],unreadable:["Unreadable entries","Voci illeggibili"],
      asset_sha256:["Report file checksums","Impronte dei file del report"],projection_sha256:["Result checksum","Impronta dei risultati"],
      citation_count:["Citations","Citazioni"],claim_count:["Claims","Affermazioni"],reference_count:["References","Fonti"],
      table_only_citation_count:["Citations in tables only","Citazioni presenti solo in tabella"],entries:["Entries","Voci"],
      warning:["Warning","Avviso"],reason:["Reason","Motivo"],kind:["Type","Tipo"],ref_number:["Reference","Fonte"],
      action:["Action","Azione"],manual_review_required:["Manual review required","Revisione manuale richiesta"],
      source_count:["Sources","Fonti"],status:["Status","Stato"],subject_id:["Subject ID","ID della voce"],
      subject_type:["Subject type","Tipo di voce"],submitted_at:["Submitted","Inviata il"],task_id:["Task ID","ID attività"]
    };
    if(fields[key])return both(...fields[key]);
    return key.includes(".") ? key : key.charAt(0).toUpperCase()+key.slice(1).replaceAll("_"," ");
  }
  function recordValue(value,key){
    if(Array.isArray(value)){
      if(!value.length)return el("span",{},t("value.not_recorded"));
      const list=el("ul",{class:"rd-record-list"});
      value.forEach(item=>list.append(add(el("li"),recordValue(item,key))));
      return list;
    }
    if(value!==null && typeof value==="object"){
      const dl=el("dl",{class:"rd-record-fields"});
      for(const [field,val] of Object.entries(value))dl.append(el("dt",{},recordName(field)),add(el("dd"),recordValue(val,field)));
      return dl;
    }
    if(key==="status" && value)return badge(value);
    if(typeof value==="boolean")return el("span",{},value ? both("Yes","Sì") : "No");
    if(typeof value==="string" && /^[a-f0-9]{64}$/i.test(value))return el("code",{class:"rd-digest"},value);
    return el("span",{class:key==="warning" ? "rd-record-warning" : ""},String(value ?? t("value.not_recorded")));
  }
  function foldDrawerBlock(block,label){
    const heading=block.querySelector(":scope > h3");
    const fold=el("details",{class:"rd-drawer-fold"});
    fold.append(el("summary",{},label || heading?.textContent));
    block.before(fold);
    heading?.remove();
    fold.append(block);
    return fold;
  }
  function linkedPairOutcome(pair){
    const group=el("span",{class:"rd-linked-outcome"});
    const result=pair?.verification?.semantic_outcome;
    group.append(outcomeBadge(pair, pair ? outcome(pair) : "no_outcome"));
    // The yellow name of an unconfirmed support already says it.
    if(result && openProposal(pair) && !(result==="supports" && unconfirmedVerdict(pair)))group.append(badge("uncertain"));
    return group;
  }
  function openLinkedPair(pair,button,parent){
    const fromClaim=!!parent.claim;
    showPair(pair,button);
    const back=el("button",{type:"button",class:"rd-parent-back"});
    back.append(directionGlyph("back"),fromClaim ? both("Back to claim","Torna all’affermazione") : both("Back to source","Torna alla fonte"));
    back.addEventListener("click",()=>{
      if(fromClaim)showClaim(parent,opener);else showSource(parent,opener,true);
      const selector=fromClaim ? ".cv-pair-verdict" : ".rd-open-pair";
      [...drawer.querySelectorAll(selector)].find(node=>node.dataset.claim===pair.claim_id && node.dataset.source===pair.ref_id && node.dataset.scope===(pair.scope || ""))?.focus();
    });
    drawer.prepend(back);
  }
  function presentClaimDrawer(item,pairs){
    const header=drawer.querySelector(".cv-drawer-header");
    header.querySelector("h2").classList.add("rd-claim-title");
    header.querySelector("h2").textContent=claimText(item);
    header.after(el("p",{class:"rd-drawer-byline"},both("Claim","Affermazione")+" "+item.display_id));
    const blocks=[...drawer.querySelectorAll(":scope > .cv-card")];
    const original=blocks.find(node=>node.querySelector("h3")?.textContent===t("heading.extracted_text"));
    const main=blocks.find(node=>node.querySelector("h3")?.textContent===t("heading.claim_considered"));
    const results=blocks.find(node=>node.querySelector("h3")?.textContent===t("heading.pair_verdicts"));
    if(main && original){
      const scope=main.querySelector("dd:last-child");
      if(scope && item.claim.claim_scope)original.append(detailList([["field.claim_scope",scope.textContent]]));
      main.remove();
    }
    if(original)foldDrawerBlock(original,both("Context in the manuscript","Contesto nel manoscritto"));
    results.classList.add("rd-claim-results");
    results.querySelector(":scope > h3").textContent=both("Verdict for each source","Verdetto per fonte");
    const list=results.querySelector(".cv-structured");
    [...list.children].forEach((button,index)=>{
      const pair=pairs[index],record=sourceById.get(pair.ref_id);
      button.dataset.claim=pair.claim_id;button.dataset.source=pair.ref_id;button.dataset.scope=pair.scope || "";
      const title=el("strong",{},[record?.display_id || pair.source_display_id,record ? sourceTitle(record) : pair.source_display_citation].filter(Boolean).join(" "));
      button.replaceChildren(linkedPairOutcome(pair),title,el("small",{},both("Open verdict and evidence","Apri verdetto e passaggi citati")),directionGlyph("forward"));
      if (pairs.some(other => other !== pair && other.ref_id === pair.ref_id))
        button.append(el("small",{},t("field.evidence_scope")+" · "+status(pair.scope)));
    });
    if(!pairs.length)list.append(el("p",{},both("No claim–source pair is available for this claim.","Nessuna coppia claim–fonte disponibile per questa affermazione.")));
    const context=original?.closest("details");
    if(context)context.before(results);
  }

  function pairMethodDetails(pair, blocks, rationale, passages) {
    const method = el("details", {class:"rd-drawer-fold rd-method"});
    method.append(add(el("summary"), reportGlyph(["list","accent"]), both("Verification method and details", "Metodo e dettagli della verifica")));
    function group(label, glyph) {
      const fold = el("details", {class:"rd-method-group"});
      fold.append(add(el("summary"),reportGlyph([glyph,"accent"]),label));
      return fold;
    }
    const notes = group(both("Model explanation","Spiegazione del modello"),"file");
    const juries = group(both("Jury decisions","Decisioni delle giurie"),"list");
    const technical = group(both("Status and technical attempts","Stato e tentativi tecnici"),"search");
    const decision = pair.decision || {};
    const displayed = new Set([...rationale.querySelectorAll("p,dd")].map(node=>node.textContent.trim()));
    const structured = [decision.supported_content,decision.unsupported_content,decision.incompatible_proposition,decision.narrative_reason]
      .some(value => typeof value === "string" && value.trim());
    for (const [label,text] of [
      ["field.explanation",structured ? null : decision.explanation],["field.reason",decision.narrative_reason],
      ["field.supported_content",decision.supported_content],["field.unsupported_content",decision.unsupported_content],
      ["field.incompatible_proposition",decision.incompatible_proposition],
      ["field.non_decidable_reason",decision.non_decidable_reason && status(decision.non_decidable_reason)]
    ]) {
      if (!text || displayed.has(text.trim())) continue;
      displayed.add(text.trim());
      if (label !== "field.explanation") notes.append(el("h4",{},t(label)));
      notes.append(el("p",{},text));
    }
    const diagnostics = pairDiagnostics(pair);
    if (diagnostics.role || diagnostics.gaps) juries.append(el("p",{class:"rd-diagnostics-note"},t("diag.note")));
    const primary = new Set([...passages.querySelectorAll("blockquote")].map(node=>node.textContent));
    const records = decision.evidence?.length ? decision.evidence : pair.verification?.evidence || [];
    for (const item of records) {
      const text = evidenceText(item);
      if (!text || primary.has(text)) continue;
      if (!notes.querySelector(".rd-context-label"))
        notes.append(el("h4",{class:"rd-context-label"},both("Context from the source","Contesto della fonte")));
      const figure = el("figure");
      figure.append(el("blockquote",{},text));
      const where = [item.section,item.locator].filter(Boolean).join(" · ");
      if (where) figure.append(el("figcaption",{},where));
      notes.append(figure);
    }
    for (const block of blocks) {
      if (block.querySelector(".cv-evidence-heading")) {block.remove();continue;}
      const heading = block.querySelector(":scope > h3");
      const title = heading?.textContent;
      const isResult = title === t("heading.pair_result");
      const isTech = isResult || title === t("heading.attempt_history");
      if (isResult) {
        // The semantic outcome is in the drawer header; the terminal cause has its own row.
        for (const dt of block.querySelectorAll("dt")) {
          if (dt.textContent === t("field.semantic_outcome") ||
              dt.nextElementSibling?.textContent === t("value.not_recorded")) {
            dt.nextElementSibling?.remove();dt.remove();
          }
        }
      }
      if (isResult || title === t("heading.model_timeline")) heading.remove();
      (isTech ? technical : juries).append(block);
    }
    notes.open = true;
    for (const section of [notes,juries,technical])
      if (section.childElementCount > 1) method.append(section);
    return method;
  }

  function presentPairDrawer(pair) {
    const claim = claimById.get(pair.claim_id);
    const source = sourceById.get(pair.ref_id);
    const verification = pair.verification || {};
    const decision = pair.decision || {};
    const header = drawer.querySelector(".cv-drawer-header");
    header.querySelector("h2").classList.add("rd-claim-title");
    header.querySelector("h2").textContent = claimText(claim);

    const blocks = [...drawer.querySelectorAll(":scope > .cv-card")];
    const basisCell = drawer.querySelector(".rd-evidence-cell");
    if (basisCell) {
      const value = basisCell.closest("dd");
      value?.previousElementSibling?.remove();
      value?.remove();
    }

    const byline = el("p", {class:"rd-drawer-byline"}, [
      claim?.display_id,
      [source?.display_id, sourceTitle(source)].filter(Boolean).join(" ")
    ].filter(Boolean).join(" · "));
    const result = outcome(pair);
    const unconfirmed = openProposal(pair);
    const verdict = el("div", {class:"rd-primary-verdict"});
    const verdictLabel = !verification.semantic_outcome ? both("No verdict", "Nessun verdetto")
      : unconfirmed ? both("Unconfirmed proposal", "Proposta non confermata") : both("Verdict", "Verdetto");
    // The label already says it is a proposal: the badge only takes its colour.
    const verdictBadge = unconfirmed && result === "supports" ? semanticBadge("supports_unconfirmed", "supports") : outcomeBadge(pair, result);
    const verdictColor = verdictBadge.style.getPropertyValue("--rd-tone") || "var(--cv-neutral)";
    verdict.style.setProperty("--verdict-color", verdictColor);
    verdict.append(el("span", {}, verdictLabel), verdictBadge);
    const diagnostics = pairDiagnostics(pair);
    if (diagnostics.role) {
      const role = el("span", {class:"cv-badge rd-semantic rd-diagnostic-role"}, `${t("diag.cited_for")}: ${diagnostics.role}`);
      role.style.setProperty("--rd-tone", "var(--cv-neutral)");
      role.prepend(reportGlyph(["pin","neutral"]));
      verdict.append(role);
    }
    if (basisCell) verdict.append(basisCell);

    const rationale = el("section", {class:"rd-rationale"});
    rationale.append(el("h3", {}, both("Why this verdict?", "Perché questo verdetto?")));
    if (result === "partial") rationale.firstChild.textContent = both("What does the source support?", "Cosa sostiene la fonte?");
    if (!verification.semantic_outcome) {
      rationale.firstChild.textContent = both("Why is there no verdict?", "Perché manca il verdetto?");
      const cause = pair.pair_state?.terminal_cause || pair.verdict_provenance?.finalizer?.terminal_cause;
      if (cause) {
        const text = cause === "no_consensus" ? both("The juries did not reach agreement.", "Le giurie non hanno raggiunto un accordo.")
          : typeof loc().messages[`guard.reason.${cause}`] === "string" ? `${t(`guard.reason.${cause}`)} ${t(`guard.action.${cause}`)}` : status(cause);
        rationale.append(add(el("p",{class:"rd-terminal-cause"}),reportGlyph(["pending","purple"]),text));
      } else if (pair.missing_verdict === "source_text_unavailable") {
        rationale.append(add(el("p",{class:"rd-terminal-cause"}),reportGlyph(["file","purple"]),`${missingVerdict(pair)}: ${[source?.display_id, sourceTitle(source)].filter(Boolean).join(" ")}`));
      }
    }
    if (openPertinence(pair))
      rationale.append(add(el("p",{class:"rd-terminal-cause"}),reportGlyph(["pending","warning"]),status(openPertinence(pair))));
    if (pair.judged_on_opening) rationale.append(el("p", {class:"rd-opening-note"}, t("value.judged_on_opening")));
    const present = value => typeof value === "string" && value.trim();
    const structured = [decision.supported_content,decision.unsupported_content,decision.incompatible_proposition,decision.narrative_reason].some(present);
    const rows = {
      supports: [["pair.source_establishes",decision.supported_content]],
      partial: [["pair.supported",decision.supported_content,"check","positive"],["pair.not_established",decision.unsupported_content,"partial","warning"]],
      contradicts: [["pair.source_states",decision.incompatible_proposition]],
    }[result]?.filter(row => present(row[1])) || [];
    if (diagnostics.gapList?.length && !rows.some(row => row[0] === "pair.not_established"))
      rows.push(["pair.not_established", "", "partial", "warning"]);
    if (rows.length) {
      const list = el("dl",{class:"rd-rationale-rows"});
      for (const [label,value,glyph,tone] of rows) {
        const term = el("dt");
        if (glyph) {
          term.style.color = "var(--cv-"+tone+")";
          term.append(reportGlyph([glyph,tone]));
        }
        term.append(t(label));
        const detail = el("dd");
        if (label === "pair.not_established" && diagnostics.gapList?.length) {
          const chips = el("div", {class:"rd-diagnostic-gaps", "aria-label":t("diag.gaps")});
          for (const gap of diagnostics.gapList) {
            const chip = el("span", {class:"cv-badge rd-semantic"}, gap);
            chip.style.setProperty("--rd-tone", "var(--cv-warning)");
            chips.append(chip);
          }
          detail.append(chips);
        }
        if (present(value)) detail.append(document.createTextNode(value));
        list.append(term,detail);
      }
      rationale.append(list);
      if (present(decision.narrative_reason)) {
        const full = el("details",{class:"rd-full-explanation"});
        full.append(el("summary",{},t("pair.full_explanation")),el("p",{},decision.narrative_reason));
        rationale.append(full);
      }
    } else {
      const explanation = decision.narrative_reason || (structured ? null : decision.explanation) || decision.incompatible_proposition || decision.supported_content || decision.unsupported_content;
      if (explanation || rationale.childElementCount === 1)
        rationale.append(el("p", {}, explanation || both("No reason was recorded.", "Motivazione non registrata.")));
    }
    const reasonIcon = reportGlyph(["reasoning","neutral"]);
    reasonIcon.style.color = verdictColor;
    rationale.firstElementChild.prepend(reasonIcon);

    const evidence = el("section", {class:"rd-quoted-evidence"});
    evidence.append(add(el("h3"), reportGlyph(["quote","accent"]), both("Passages from the source", "Passaggi della fonte")));
    const items = verification.semantic_outcome
      ? (decision.evidence?.length ? decision.evidence : verification.evidence) || []
      : [];
    for (const [index,item] of items.entries()) {
      const text = evidenceText(item);
      if (!text || !text.trim()) continue;
      const figure = el("figure");
      figure.dataset.summarySpan = "e" + (index + 1);
      figure.append(el("blockquote", {}, text));
      const location = [item.section,item.locator].filter(Boolean).join(" · ");
      if (location) figure.append(el("figcaption", {}, location));
      evidence.append(figure);
    }
    if (evidence.childElementCount === 1 && verification.semantic_outcome)
      evidence.append(el("p", {}, both("No source passage was recorded.", "Nessun passaggio della fonte registrato.")));
    const versionNote = versionNoteText(pairTextEntry(pair), Boolean(pair.verification?.semantic_outcome));
    if (versionNote) rationale.append(el("p", {class: "rd-version-note"}, versionNote));
    rationale.append(...nextStepLines(nextStepRows().filter(row =>
      row.claim_id === pair.claim_id && row.ref_id === pair.ref_id)));
    header.after(byline,verdict,rationale);
    const indirect = secondhandCard(secondhand.filter(row => row.claim_id === pair.claim_id && row.ref_id === pair.ref_id));
    if (indirect) rationale.after(indirect);
    if (evidence.childElementCount > 1) rationale.after(evidence);
    const audit = drawer.querySelector(":scope > .cv-audit");
    audit?.querySelector("summary")?.prepend(reportGlyph(["audit","neutral"]));
    drawer.insertBefore(pairMethodDetails(pair,blocks,rationale,evidence),audit);
  }

  function openPairFromRoute(main) {
    const {view,params} = readRoute();
    if (view === "pairs" && params.has("claim") && params.has("ref")) {
      const matches = [...main.querySelectorAll("tbody tr")].filter(row =>
        row._reportItem?.claim_id === params.get("claim") && row._reportItem?.ref_id === params.get("ref") && (!params.has("scope") || row._reportItem.scope === params.get("scope")));
      if (matches.length === 1) {
        const row = matches[0];
        showPair(row._reportItem,row);
        drawer.dataset.fromRoute = "1";
        return;
      }
    }
    if (!drawer.hidden) close(false);
  }

  const sortState = new Map();
  const widthState = new Map();
  const minWidth = 72;
  const words = () => document.documentElement.lang.toLowerCase().startsWith("it")
    ? {sort:"Ordina per", reverse:"Attiva per invertire l’ordinamento", resize:"Ridimensiona la colonna", ascending:"crescente", descending:"decrescente"}
    : {sort:"Sort by", reverse:"Activate to reverse sorting", resize:"Resize column", ascending:"ascending", descending:"descending"};

  function setupReportTables(main) {
    if (!main) return;
    main.querySelectorAll(".cv-table-wrap table").forEach((table, tableIndex) => {
      const headers = [...table.querySelectorAll("thead th")];
      if (!headers.length || !table.tBodies[0]) return;
      const view = table.closest('[id^="chapter-"]')?.id || main.dataset.view || "view";
      const key = `${view}:${tableIndex}`;
      let cols = table.querySelector("colgroup");
      if (!cols) { cols = document.createElement("colgroup"); table.prepend(cols); }
      while (cols.children.length < headers.length) cols.append(document.createElement("col"));
      const savedWidths = widthState.get(key);
      if (savedWidths) applyWidths(table, cols, savedWidths);

      headers.forEach((th, index) => {
        if (th.dataset.tableControls === "ready") return;
        th.dataset.tableControls = "ready";
        const label = th.textContent.trim();
        const button = document.createElement("button");
        button.type = "button";
        button.className = "cv-table-sort";
        button.append(document.createTextNode(label));
        const arrow = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        arrow.setAttribute("viewBox", "0 0 12 12"); arrow.setAttribute("aria-hidden", "true");
        arrow.classList.add("cv-table-sort-icon");
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", "M3 4.5 6 7.5 9 4.5"); arrow.append(path); button.append(arrow);
        button.addEventListener("click", () => {
          const previous = sortState.get(key);
          const direction = previous?.index === index && previous.direction === "ascending" ? "descending" : "ascending";
          sortState.set(key, {index, direction});
          const collator = new Intl.Collator(document.documentElement.lang || undefined, {numeric:true, sensitivity:"base"});
          const rows = [...table.tBodies[0].rows];
          rows.sort((a,b) => {
            const av = cellValue(a.cells[index]), bv = cellValue(b.cells[index]);
            const an = numeric(av), bn = numeric(bv);
            const cmp = an !== null && bn !== null ? an - bn : collator.compare(av,bv);
            return (direction === "ascending" ? cmp : -cmp) || (Number(a.dataset.originalOrder)-Number(b.dataset.originalOrder));
          });
          rows.forEach(row => table.tBodies[0].append(row));
          headers.forEach((header,i) => {
            const control = header.querySelector(".cv-table-sort");
            if (i === index) { header.setAttribute("aria-sort", direction); control?.setAttribute("aria-label", `${words().sort} ${header.dataset.label}, ${words()[direction]}. ${words().reverse}`); }
            else {
              header.removeAttribute("aria-sort");
              control?.removeAttribute("data-direction");
              control?.setAttribute("aria-label", `${words().sort} ${header.dataset.label}`);
            }
          });
          button.dataset.direction = direction;
        });
        button.setAttribute("aria-label", `${words().sort} ${label}`);
        th.dataset.label = label;
        th.replaceChildren(button);

        const resize = document.createElement("span");
        resize.className = "cv-table-resize"; resize.tabIndex = 0;
        resize.setAttribute("role","separator"); resize.setAttribute("aria-orientation","vertical");
        resize.setAttribute("aria-label", `${words().resize}: ${label}`); resize.setAttribute("aria-valuemin",String(minWidth));
        const readWidths = () => [...cols.children].map((col,i) => col.getBoundingClientRect().width ||
          Math.max(i === 0 ? 225 : 90, headers[i].getBoundingClientRect().width));
        const setWidth = value => {
          const values = readWidths(); values[index] = Math.max(minWidth, Math.round(value));
          applyWidths(table, cols, values); widthState.set(key, values);
          resize.setAttribute("aria-valuenow",String(values[index]));
        };
        resize.addEventListener("pointerdown", event => {
          event.preventDefault();
          const initial = readWidths(); applyWidths(table, cols, initial);
          resize.setAttribute("aria-valuenow",String(initial[index]));
          resize.setPointerCapture(event.pointerId);
          const startX = event.clientX, startW = initial[index];
          const move = e => setWidth(startW + e.clientX - startX);
          const done = () => {
            resize.removeEventListener("pointermove",move); resize.removeEventListener("pointerup",done);
            resize.removeEventListener("pointercancel",done); resize.removeEventListener("lostpointercapture",done);
          };
          resize.addEventListener("pointermove",move); resize.addEventListener("pointerup",done,{once:true});
          resize.addEventListener("pointercancel",done,{once:true}); resize.addEventListener("lostpointercapture",done,{once:true});
        });
        resize.addEventListener("keydown", event => {
          if (!["ArrowLeft","ArrowRight","Home"].includes(event.key)) return;
          event.preventDefault(); const current = readWidths()[index];
          setWidth(event.key === "Home" ? minWidth : current + (event.key === "ArrowRight" ? 16 : -16));
        });
        resize.setAttribute("aria-valuenow",String(Math.round(cols.children[index].getBoundingClientRect().width || th.getBoundingClientRect().width)));
        th.append(resize);
      });
      [...table.tBodies[0].rows].forEach((row,i) => { if (!row.hasAttribute("data-original-order")) row.dataset.originalOrder=String(i); });
      const current = sortState.get(key);
      if (current) {
        const button = headers[current.index]?.querySelector(".cv-table-sort");
        if (button && !button.dataset.direction) {
          sortState.set(key,{index:current.index,direction:current.direction === "ascending" ? "descending" : "ascending"}); button.click();
        }
      }
    });
  }
  function applyWidths(table, cols, values) {
    values.forEach((width,i) => { if (cols.children[i]) cols.children[i].style.width=`${width}px`; });
    const total = values.reduce((sum,width) => sum + width,0);
    table.style.width = `${total}px`; table.style.minWidth = `${total}px`;
  }
  function cellValue(cell) {
    const status=cell.querySelector(".cv-badge,[data-status]");
    return (status?.textContent || cell.textContent || "").trim().replace(/\s+/g," ");
  }
  function numeric(value) {
    const normalized=value.replace(/[\s,]/g,"");
    if (!normalized || !/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(normalized)) return null;
    const number=Number(normalized); return Number.isFinite(number) ? number : null;
  }


  // Local, offline search across the report projection. Kept separate from the
  // table filters so report-wide results never overwrite their URL state.
  const reportSearchNormalize = value => String(value ?? "")
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase().trim();

  const reportOutcomeAliases = {
    supports: ["support", "supported", "supports", "full support", "complete support", "fully supported", "sostegno", "sostiene", "sostenuta", "pieno supporto", "supporto completo", "pienamente supportata", "confermato", "conferma"],
    partial: ["partial", "partially supported", "partial support", "parziale", "supporto parziale", "sostegno parziale"],
    contradicts: ["contradict", "contradicts", "contradiction", "contrary", "opposes", "contraddice", "contraddizione", "contrario"],
    related: ["related", "relevant", "related only", "correlated", "correlato", "pertinente", "solo correlata"],
    off_topic: ["off topic", "off-topic", "irrelevant", "fuori tema", "non pertinente"],
    non_decidable: ["non decidable", "undecidable", "uncertain", "cannot decide", "not decidable", "non decidibile", "indeterminato", "incerto"],
    unresolved: ["unresolved", "missing", "no outcome", "not assessed", "irrisolto", "mancante", "non valutato"]
  };

  const reportSearchKind = (item, kind) => kind || (item?.reference ? "source" : item?.claim ? "claim" :
    item?.claim_id && item?.ref_id ? "pair" : "other");

  const reportSearchValue = (item, kind) => {
    if (!item) return "";
    kind = reportSearchKind(item, kind);
    if (kind === "claim") {
      const pairs = byClaim.get(item.claim?.id) || [];
      const sources = pairs.map(pair => sourceById.get(pair.ref_id)).filter(Boolean);
      return [item.display_id, item.focus_text, item.claim?.sentence, item.claim?.marker_raw,
        sources.map(source => [source.display_id, source.display_citation, source.display_author,
          source.reference?.title, source.reference?.authors]), pairs.map(reportPairSearchValue)].join(" ");
    }
    if (kind === "source") {
      const ref = item.reference || {};
      const pairs = bySource.get(ref.id) || [];
      const claims = pairs.map(pair => claimById.get(pair.claim_id)).filter(Boolean);
      return [item.display_id, item.display_citation, item.display_author, ref.title,
        ref.raw_entry, ref.authors, ref.container, ref.year, ref.publisher, item.resolve?.canonical_title,
        claims.map(claim => [claim.display_id, claim.focus_text, claim.claim?.sentence]),
        pairs.map(reportPairSearchValue)].join(" ");
    }
    if (kind === "pair") return reportPairSearchValue(item);
    return Object.values(item).flat(Infinity).filter(v => typeof v === "string" || typeof v === "number").join(" ");
  };

  const reportPairSearchValue = item => {
    const semantic = outcome(item);
    const claim = claimById.get(item?.claim_id);
    const source = sourceById.get(item?.ref_id);
    const aliases = reportOutcomeAliases[semantic] || [];
    const visibleStatus = status(outcomeKey(item, semantic));
    return [item?.claim_display_id, item?.source_display_id, item?.source_display_citation,
      semantic, item?.verification?.result_class, item && shownStatus(item),
      claim?.focus_text, claim?.claim?.sentence, source?.reference?.title,
      source?.display_citation, source?.display_author, source?.reference?.authors,
      visibleStatus, aliases].join(" ");
  };

  function reportMatchesQuery(item, query, kind) {
    const terms = reportSearchNormalize(query).split(/\s+/).filter(Boolean);
    if (!terms.length) return true;
    kind = reportSearchKind(item, kind);
    const text = reportSearchNormalize(reportSearchValue(item, kind));
    return terms.every(term => text.includes(term));
  }


  function setupReportSearch(main) {
    const filters = main.querySelector("#chapter-claims .cv-filters, #chapter-sources .cv-filters, #chapter-pairs .cv-filters");
    if (!filters || main.querySelector(".rd-source")) return;

    const section = el("section", {class: "report-search"});
    const controls = el("div", {class: "report-search-controls"});
    const glyph = el("span", {class: "report-search-glyph", "aria-hidden": "true"}, "⌕");
    const input = el("input", {id: "report-search-input", type: "search", autocomplete: "off",
      placeholder: both("Title, author, claim, or outcome", "Titolo, autore, affermazione o esito"),
      "aria-label": both("Search this table", "Cerca nella tabella")});
    const clear = el("button", {type: "button", class: "report-search-clear", hidden: "",
      "aria-label": both("Clear search", "Cancella la ricerca")}, both("Clear", "Cancella"));
    const live = el("p", {class: "report-search-live", role: "status", "aria-live": "polite", "aria-atomic": "true"});
    controls.append(glyph, input, clear);
    section.append(controls, live);
    filters.before(section);

    function update() {
      const query = input.value.trim();
      clear.hidden = !query;
      if (!query) live.textContent = "";
      const params = readRoute().params;
      if ((params.get("q") || "") !== query) {
        if (query) params.set("q", query); else params.delete("q");
        history.replaceState(null, "", routeHash(active, params));
      }
      const table = filters.parentElement.querySelector(".cv-table-wrap");
      if (!table) return;
      let count = 0;
      for (const row of table.querySelectorAll("tbody tr")) {
        row.hidden = !reportMatchesQuery(row._reportItem,query);
        if (!row.hidden) count++;
      }
      live.textContent = query ? (count ? count + " " + both("matching rows", "righe trovate") : t("empty.no_results")) : "";
    }
    input.addEventListener("input", update);
    input.addEventListener("keydown", event => {
      if (event.key === "Escape" && input.value) { input.value = ""; update(); }
    });
    clear.addEventListener("click", () => { input.value = ""; update(); input.focus(); });
    input.value = readRoute().params.get("q") || "";
    update();
  }

  function addOverviewSourceLinks(hero) {
    const review=el("section",{class:"rd-review"});
    const ids=new Set((state.projection.attention || []).filter(entry=>entry.entity==="source").map(entry=>entry.ref_id));
    const items=[...sourceById.values()].filter(item=>ids.has(item.reference.id));
    if(!items.length){
      const empty=el("p",{class:"rd-empty"});
      empty.append(icon("check"),both("No sources flagged for review","Nessuna fonte da esaminare"));
      review.append(empty);
    } else {
      const title=el("h2",{},items.length===1 ? both("Source to inspect","Fonte da esaminare") : both("Sources to inspect","Fonti da esaminare"));
      if(items.length>1) title.append(el("span",{class:"rd-count"},items.length));
      review.append(title);
      const more=el("details");
      const toggle=el("summary");
      const updateToggle=()=>{toggle.textContent=more.open ? both("Show fewer","Mostra meno") : both("Show all","Mostra tutte")+" ("+items.length+")";};
      updateToggle();more.addEventListener("toggle",updateToggle);more.append(toggle);
      items.forEach((item,index)=>{
        const jump=el("button",{type:"button",class:"rd-jump"});
        if(index===0) jump.id="open-flagged";
        jump.addEventListener("click",()=>navigate("sources",{ref:item.reference.id}));
        const summary=el("span",{class:"rd-jump-text"});
        summary.append(el("strong",{},sourceTitle(item)),el("small",{},both("Source","Fonte")+" "+item.display_id));
        const flag=el("span",{class:"rd-flag"});
        const count=bibliographicReviewLabels(item).length;
        const resolution=item.resolve || {};
        const reason=bibliographicConcern(item).level || (citedWorkRetracted(item) ? "retracted" : resolution.reference_status_tag || sourceIdentityStatus(item));
        const label=count+" "+(count===1 ? both("bibliographic finding","rilievo bibliografico") : both("bibliographic findings","rilievi bibliografici"));
        if(hardSource(item)) flag.classList.add("rd-serious");
        flag.append(icon("warning"),count && !hardSource(item) ? label : reason && reason!=="resolved" ? (reason===resolution.reference_status_tag ? tagStatus(resolution) : status(reason)) : both("To review","Da esaminare"));
        jump.append(icon("file"),summary,flag,directionGlyph("forward"));
        (index<3 ? review : more).append(jump);
      });
      if(items.length>3) review.append(more);
    }
    hero.insertBefore(review,hero.lastElementChild);
  }


  // A selected source can be addressed directly from a finding, independently of table filters.
  function sourceFindingPage(item) {
    const wrap = el("article", {class:"rd-source"});
    const back = btn("",both("Back to overview","Torna alla panoramica"),()=>navigate("overview"),"rd-back");
    back.append(directionGlyph("back"),t("nav.overview"));
    const ref = item.reference;
    const header = el("h1",{tabindex:"-1"},sourceTitle(item));
    wrap.append(add(el("div",{class:"rd-path"}),back,el("span",{},"/"),el("span",{},item.display_id)),header);
    if (ref.container) wrap.append(el("p",{class:"rd-byline"},ref.container));
    const identity = sourceIdentityStatus(item);
    const identityConfirmed = ["resolved","identified","operator_attested","operator_attested_reused"].includes(identity);
    const bibliographic = item.bibliographic_verdict || {};
    const nothingToReview = identityConfirmed && [1,2].includes(bibliographic.level) && bibliographic.code !== "verified_minor_error";
    const verdict = el("section",{class:"rd-verdict"+(nothingToReview ? " rd-verdict-confirmed" : "")});
    verdict.append(add(el("h2"),reportGlyph(identityConfirmed?["check","positive"]:["search","warning"]),[status(identity),acceptedIdentityWarningText(item),libraryReuseText(operatorAttestationReuseDate(item))].filter(Boolean).join(" · ")));
    verdict.append(verdictBadge(item), ...verdictNotes(item).map(note => el("p",{},note)));
    wrap.append(verdict);
    const labels = bibliographicReviewLabels(item);
    if (labels.length) {
      const findings = el("section",{class:"rd-findings"});
      findings.append(add(el("h3"),reportGlyph(["list","accent"]),both("Bibliographic findings","Rilievi bibliografici"),el("span",{class:"rd-count"},labels.length)));
      for (const label of labels) {
        const glyph = {not_found_after_completed_searches:"search",no_compatible_article_at_cited_coordinates:"pin",cited_pages_inside_other_work:"pin",hard_identifier_error:"alert"}[label.code] || "file";
        const provider = (label.providers || [label.provider]).filter(Boolean).map(status).join(" · ");
        findings.append(add(el("div",{class:"rd-finding"}),reportGlyph([glyph,"warning"]),
          add(el("div"),el("strong",{},status(label.code)),el("p",{},reviewLabelText(label))),el("small",{},provider)));
      }
      wrap.append(findings);
    }
    if (ref.raw_entry) wrap.append(add(el("section",{class:"rd-citation"}),
      add(el("h3"),reportGlyph(["file","neutral"]),both("As cited in the manuscript","Citazione nel manoscritto")),quote(ref.raw_entry)));
    const text = both("View the complete source record","Apri la scheda completa della fonte");
    const full = btn(text,text,()=>showSource(item,full),"rd-record");
    wrap.append(full);
    return wrap;
  }

  function enhanceReport(main) {
    const chapter = main.querySelector("#chapter-"+active);
    const selected = active === "sources" && sourceById.get(query().get("ref"));
    if (selected) {
      const page = sourceFindingPage(selected);
      main.querySelector(".report-title")?.remove();
      chapter.replaceChildren(page);
      page.querySelector("h1").focus({preventScroll:true});
    } else if (active === "overview") {
      main.classList.add("rd-overview");
      addOverviewSourceLinks(chapter.querySelector(".cv-hero"));
      styleRiskRows(main);
    }
    if (active==="overview" || selected) setupFindings(main);
    setupReportSearch(main);
    setupReportTables(main);
    openPairFromRoute(main);
  }

  const svgShapes = {
    "analysis": [["path",{"d":"M5 2h9l5 5v15H5z M14 2v6h5 M8 12h8 M8 16h6"}]],
    "file": [["path",{"d":"M3 1h12l6 6v16H3z M15 1v7h6"}]],
    "library": [["path",{"d":"M3 4h4v17H3z M10 4h4v17h-4z M16 5l4-1 3 16-4 1z"}]],
    "review-check": [["rect",{"x":"5","y":"4","width":"14","height":"18","rx":"2"}],["rect",{"x":"9","y":"2","width":"6","height":"4","rx":"1"}],["path",{"d":"m8 12 2 2 5-5M8 18h8"}]],
    "settings": [["path",{"d":"m10 2 4 0 .6 3 2 .9 2.7-1.2 2 3.5-2.2 2v2.4l2.2 2-2 3.5-2.7-1.2-2 .9-.6 3h-4l-.6-3-2-.9-2.7 1.2-2-3.5 2.2-2v-2.4l-2.2-2 2-3.5 2.7 1.2 2-.9z"}],["circle",{"cx":"12","cy":"12","r":"3"}]],
    "console": [["rect",{"x":"2","y":"4","width":"20","height":"16","rx":"2"}],["path",{"d":"m6 8 4 4-4 4 M13 16h5"}]],
    "shield": [["path",{"d":"m12 2 9 4v6c0 6-9 10-9 10S3 18 3 12V6z m-5 10 3 3 7-7"}]],
    "menu": [["path",{"d":"M4 6h16M4 12h16M4 18h16"}]],
    "sun": [["circle",{"cx":"12","cy":"12","r":"4"}],["path",{"d":"M12 1v2 M12 21v2 M1 12h2 M21 12h2 M4 4l1.5 1.5 M18.5 18.5 20 20 M4 20l1.5-1.5 M18.5 5.5 20 4"}]],
    "moon": [["path",{"d":"M21 14A9 9 0 1 1 10 3a7 7 0 0 0 11 11z"}]],
    "check": [["circle",{"cx":"12","cy":"12","r":"9"}],["path",{"d":"m7 12 3 3 7-7"}]],
    "alert": [["path",{"d":"M12 3 22 21H2L12 3Z"}],["path",{"d":"M12 9v5m0 3h.01"}]],
    "warning": [["circle",{"cx":"12","cy":"12","r":"10","fill":"currentColor"}],["path",{"d":"M12 6v7m0 4h.01","stroke":"#fff","stroke-width":"2","stroke-linecap":"round"}]],
    "glyph-reasoning": [["path",{"d":"M20 13a3 3 0 0 1-3 3H9l-5 4V6a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3z"}],["path",{"d":"M8 8h8m-8 4h5"}]],
    "glyph-quote": [["path",{"d":"M4 15c0-4 2-7 6-9M4 15h6v5H4zm10 0c0-4 2-7 6-9m-6 9h6v5h-6z"}]],
    "glyph-audit": [["path",{"d":"M6 3h9l4 4v14H6zM14 3v5h5m-10 6 2 2 4-4"}]],
    "glyph-close": [["path",{"d":"m6 6 12 12M18 6 6 18"}]],
    "glyph-check": [["circle",{"cx":"12","cy":"12","r":"8.5"}],["path",{"d":"m8 12 2.6 2.6L16 9.2"}]],
    "glyph-partial": [["circle",{"cx":"12","cy":"12","r":"8.5"}],["path",{"d":"M12 3.5v17a8.5 8.5 0 0 1 0-17Z","fill":"currentColor","stroke":"none","opacity":".52"}]],
    "glyph-pending": [["path",{"d":"M6 3.5h12m-12 17h12M7.5 4v3.5c0 2 3 3.5 4.5 4.5-1.5 1-4.5 2.5-4.5 4.5V20m9-16v3.5c0 2-3 3.5-4.5 4.5 1.5 1 4.5 2.5 4.5 4.5V20"}]],
    "glyph-conflict": [["path",{"d":"M3 8h15m-4-4 4 4-4 4M21 16H6m4-4-4 4 4 4"}]],
    "glyph-link": [["path",{"d":"m10 14 4-4m-5.5 1-2 2a3.9 3.9 0 0 0 5.5 5.5l2-2m1.5-3.5 2-2A3.9 3.9 0 0 0 12 5.5l-2 2"}]],
    "glyph-divergent": [["path",{"d":"M5 19v-3c0-3 3-3 6-5l7-6m-5 0h5v5M5 5l4 4m4 5 5 4m-5 0h5v-5"}]],
    "glyph-alert": [["path",{"d":"m12 3 9 17H3L12 3Z"}],["path",{"d":"M12 9v4m0 3v.1"}]],
    "glyph-stop": [["path",{"d":"m8 3 8 0 5 5v8l-5 5H8l-5-5V8Z"}],["path",{"d":"M8 12h8"}]],
    "glyph-search": [["circle",{"cx":"10","cy":"10","r":"6.5"}],["path",{"d":"m15 15 5 5"}]],
    "glyph-file": [["path",{"d":"M5 3h9l5 5v13H5Zm9 0v6h5M8 13h8m-8 4h5"}]],
    "glyph-list": [["path",{"d":"m3 7 2 2 3-4m2 3h11M3 16l2 2 3-4m2 3h11"}]],
    "glyph-pin": [["path",{"d":"M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 0 1 14 0Z"}],["circle",{"cx":"12","cy":"10","r":"2.5"}]],
    "glyph-unlink": [["path",{"d":"m4 4 16 16M8 12l-2 2a3.5 3.5 0 0 0 5 5l2-2m0-10 2-2a3.5 3.5 0 0 1 5 5l-2 2"}]],
    "arrow": [["path",{"d":"M5 12h14m-6-6 6 6-6 6"}]],
    "chevron": [["path",{"d":"m5 9 7 7 7-7"}]],
  };
  function svgIcon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    for (const [key, value] of Object.entries({viewBox:"0 0 24 24",fill:"none",stroke:"currentColor","stroke-width":"1.7","stroke-linecap":"round","stroke-linejoin":"round","aria-hidden":"true",focusable:"false"}))
      svg.setAttribute(key,value);
    for (const [tag, attrs] of svgShapes[name] || svgShapes.file) {
      const shape = document.createElementNS(ns, tag);
      for (const [key,value] of Object.entries(attrs)) shape.setAttribute(key,value);
      svg.append(shape);
    }
    return svg;
  }
  const names = {overview:"analysis",claims:"file",sources:"library",pairs:"review-check",secondhand:"glyph-link",method:"settings",diagnostics:"console",provenance:"shield"};
  const both = (en,it) => localeId === "it" ? it : en;
  const icon = name => add(el("span",{class:"report-icon","aria-hidden":"true"}),svgIcon(name));
  function btn(text, label, action, cls) {
    const button = el("button",{type:"button",class:cls,"aria-label":label},text);
    button.addEventListener("click",action);
    return button;
  }
  function sectionIcon(heading,name) {
    heading.classList.add("with-icon");
    heading.prepend(icon(name));
  }
  function aiSummarySection() {
    const summary = state.ai_summary;
    if (!summary?.observations?.length) return null;
    const meta = state.ai_summary_metadata || {};
    const section = el("section", {class:"rd-ai-summary", "aria-labelledby":"ai-summary-heading", lang:summary.language});
    const heading = el("h2", {id:"ai-summary-heading"}, t("ai_summary.title"));
    sectionIcon(heading,"file");
    const head = add(el("div",{class:"rd-ai-summary-heading"}),heading,
      el("span",{class:"rd-ai-summary-model"},[meta.backend,meta.model].filter(Boolean).join(" / ")));
    section.append(head,el("p",{class:"rd-ai-summary-note"},t("ai_summary.scope")));
    if (summary.language !== localeId)
      section.append(el("p",{class:"rd-ai-summary-note"},t("ai_summary.original_language",{language:summary.language.toUpperCase()})));
    const paragraphs = el("div",{class:"rd-ai-summary-prose"});
    for (const observation of summary.observations) {
      const paragraph = el("p",{},observation.text);
      for (const ref of observation.evidence || []) {
        const claim = claimById.get(ref.claim_id), source = sourceById.get(ref.ref_id);
        const matches = (state.projection.pairs || []).filter(pair => pair.claim_id === ref.claim_id && pair.ref_id === ref.ref_id && pair.scope === ref.scope);
        const pair = matches.length === 1 ? matches[0] : null;
        const label = ref.kind === "claim" ? claim?.display_id || ref.claim_id
          : ref.kind === "source" ? source?.display_id || ref.ref_id
          : [claim?.display_id || ref.claim_id,source?.display_id || ref.ref_id].join(" · ");
        if ((ref.kind === "claim" && !claim) || (ref.kind === "source" && !source) || (["pair","evidence"].includes(ref.kind) && !pair)) continue;
        const button = btn(label,t("ai_summary.open_evidence",{reference:label}),()=>{
          if (ref.kind === "claim") showClaim(claim,button);
          else if (ref.kind === "source") showSource(source,button);
          else {
            showPair(pair,button);
            if (ref.kind === "evidence") {
              const figures = [...drawer.querySelectorAll(".rd-quoted-evidence figure")];
              const target = figures.find(figure => figure.dataset.summarySpan === ref.span_id) || drawer.querySelector(".rd-quoted-evidence");
              if (target) {target.classList.add("rd-ai-linked-evidence");target.scrollIntoView({block:"nearest"});}
            }
          }
        },"rd-ai-summary-ref");
        button.dataset.kind = ref.kind;
        paragraph.append(document.createTextNode(" "),button);
      }
      paragraphs.append(paragraph);
    }
    const provenance = el("details",{class:"rd-ai-summary-provenance"});
    provenance.append(add(el("summary"),icon("shield"),t("ai_summary.provenance")));
    const list = el("dl");
    for (const [key,value] of [
      ["ai_summary.model",[meta.backend,meta.model].filter(Boolean).join(" / ")],
      ["ai_summary.language",summary.language.toUpperCase()],
      ["ai_summary.created",meta.created_at],
      ["ai_summary.summary_hash",meta.summary_sha256],
      ["ai_summary.input_hash",meta.input_sha256],
      ["ai_summary.results_hash",meta.results_sha256],
    ]) {
      if (value === undefined || value === null || value === "") continue;
      list.append(el("dt",{},t(key)),el("dd",{},value));
    }
    provenance.append(el("p",{},t("ai_summary.sealed")),list);
    section.append(paragraphs,provenance);
    return section;
  }
  function layoutOverview(chapter) {
    const hero = chapter.querySelector(".cv-hero");
    if (!hero) return;
    const coverage = hero.firstElementChild;
    const verdict = hero.querySelector(".cv-hero-assessment");
    const counts = verdict.querySelector(".cv-assessment-counts");
    const issues = el("section",{class:"report-issues"});
    issues.append(el("h3",{},both("Findings","Rilievi")),counts);
    const assessment = state.projection.overview.assessment || {};
    const categories = [["hard_findings","alert"],["review_findings","review-check"],["minor_findings","file"],["technical_findings","console"]]
      .filter(([key]) => Number(assessment[key]) > 0);
    counts.querySelectorAll(":scope > div").forEach((row,index) => {
      const [key,name] = categories[index];
      row.dataset.kind = key;
      row.prepend(icon(name));
    });
    hero.replaceChildren(verdict,issues,coverage);
    const summary = aiSummarySection();
    if (summary) hero.after(summary);
    const headings = new Map([["heading.manuscript_findings","analysis"],["heading.run_quality","review-check"],["heading.reference_lists","alert"],["heading.needs_review","alert"],["heading.retracted_sources","warning"]].map(([key,name])=>[t(key),name]));
    for (const heading of chapter.querySelectorAll(".cv-section-title")) {
      if(headings.has(heading.textContent)) sectionIcon(heading,headings.get(heading.textContent));
    }
  }
  const apply = () => {
    const root = document.documentElement;
    for (const [key,value] of Object.entries(state.catalog.themes[themeId].tokens)) root.style.setProperty(key,value);
    root.dataset.theme = themeId;
    root.dataset.layout = "side";
    root.lang = loc().language_tag;
    root.dir = loc().direction;
    document.title = manuscript() + " · Callimachus";
  };
  const render = () => {
    if (!viewNames.includes(active)) active = "overview";
    apply();
    app.replaceChildren();
    const shell = el("div",{class:"report-shell"});
    const menu = el("button",{type:"button",class:"report-menu","aria-label":t("action.open_navigation"),"aria-controls":"cv-sidebar","aria-expanded":"false"});
    menu.append(icon("menu"));
    const setNavigationOpen = open => {
      shell.classList.toggle("menu-open",open);
      menu.setAttribute("aria-expanded",String(open));
      menu.setAttribute("aria-label",t(open ? "a11y.close_navigation" : "action.open_navigation"));
    };
    menu.addEventListener("click",()=>setNavigationOpen(!shell.classList.contains("menu-open")));
    const brand = el("button", {type: "button", class: "cv-brand", "aria-label": t("nav.overview")});
    brand.classList.add("report-brand");
    const brandImage = el("img", {class: "cv-brand-logo", src: state.brand_logo, alt: t("app.brand")});
    if (["dark","high_contrast"].includes(themeId)) brandImage.src = state.brand_logo_dark;
    brand.append(brandImage);
    brand.addEventListener("click", () => { setNavigationOpen(false); navigate("overview"); });
    const controls = el("div",{class:"report-actions"});
    const languages = el("div",{class:"report-lang"});
    const choices = el("div",{id:"language-choices",class:"report-pop",hidden:"","aria-label":t("a11y.locale_selector")});
    const locale = btn(localeId.toUpperCase(),t("a11y.locale_selector"),()=>{
      choices.hidden = !choices.hidden;
      locale.setAttribute("aria-expanded",String(!choices.hidden));
      if (!choices.hidden) choices.querySelector("button")?.focus();
    },"report-lang-code");
    locale.setAttribute("aria-expanded","false");
    locale.setAttribute("aria-controls","language-choices");
    for (const [id,language] of Object.entries(state.catalog.locales)) {
      if (id === localeId) continue;
      const choice = btn(language.native_name,language.native_name,()=>{
        localeId = id; render(); app.querySelector(".report-lang-code").focus();
      });
      choice.lang = language.language_tag;
      choices.append(choice);
    }
    languages.append(locale,choices);
    languages.addEventListener("focusout",event=>{
      if (!languages.contains(event.relatedTarget)) {choices.hidden=true;locale.setAttribute("aria-expanded","false");}
    });
    const dark = themeId === "dark" || themeId === "high_contrast";
    const target = dark ? "callimachus" : "dark";
    const themeLabel = dark ? both("Switch to light theme","Passa al tema chiaro") : both("Switch to dark theme","Passa al tema scuro");
    const theme = btn("",themeLabel,()=>{
      themeId = target; render(); app.querySelector(".report-theme").focus();
    },"report-theme");
    theme.title = themeLabel; theme.append(icon(dark ? "sun" : "moon"));
    controls.append(languages);
    if (state.catalog.themes[target]) controls.append(theme);
    controls.append(btn(t("action.print"),t("action.print"),()=>window.print(),"report-print"));
    const header = add(el("header",{class:"report-head"}),menu,brand,el("span",{class:"report-header-title"},t("app.title")),controls);
    const sidebar = el("nav",{class:"report-nav",id:"cv-sidebar","aria-label":t("a11y.main_navigation")});
    sidebar.append(el("p",{class:"report-nav-label"},both("Contents","Indice")));
    const navCounts = {claims:state.projection.claims.length,sources:state.projection.sources.length,pairs:state.projection.pairs.length};
    for (const name of viewNames) {
      const link = btn("",t("nav."+name),()=>{setNavigationOpen(false);navigate(name);},"report-nav-link");
      link.append(icon(names[name]),el("span",{},t("nav."+name)));
      if (navCounts[name] !== undefined) link.append(el("small",{},navCounts[name]));
      if (active===name) link.setAttribute("aria-current","page");
      sidebar.append(link);
    }
    const main = el("main",{class:"cv-main"});
    const title = el("h1",{class:"cv-title"},active==="overview" ? manuscript() : t("nav."+active));
    if (active!=="overview") {title.classList.add("rd-section-title");sectionIcon(title,names[active]);}
    main.append(add(el("header",{class:"report-title"}),title,el("p",{class:"cv-subtitle"},active==="overview" ? t("app.subtitle") : manuscript())));
    const debug = debugNotice();
    if (debug) main.append(debug);
    if (state.preview) main.append(card(el("p",{class:"cv-preview"},t("preview.not_audit_ready"))));
    const chapter = el("div",{class:"report-chapter",id:"chapter-"+active,"data-section":active});
    const views = {overview, claims, sources, pairs, secondhand: secondhandPages, method: configuration, diagnostics: () => structured("heading.diagnostic_summary", state.projection.diagnostics), provenance};
    chapter.append(views[active]());
    if (active==="overview") {main.classList.add("rd-overview");layoutOverview(chapter);}
    else {
      const heading = chapter.querySelector(":scope > .cv-section > h2.cv-section-title");
      if (heading?.textContent === title.textContent) heading.remove();
    }
    main.append(chapter);
    shell.append(header,sidebar,main); app.append(shell,backdrop,drawer);
    enhanceReport(main);
    shell.addEventListener("keydown",event=>{
      if(event.key!=="Escape") return;
      if (!choices.hidden) {choices.hidden=true;locale.setAttribute("aria-expanded","false");locale.focus();}
      else if(shell.classList.contains("menu-open")) {setNavigationOpen(false);menu.focus();}
    });
  };
  window.addEventListener("hashchange", () => { active = readRoute().view; render(); });
  render();
})();
