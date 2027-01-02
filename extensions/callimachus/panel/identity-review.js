/* Identity review: the stored source and the user's decision on it. */
function renderIdentity(request) {
  const host = $("#identityReview");
  if (!request || request.mode !== "identity") {
    host.dataset.identityViewKey = "";
    host.replaceChildren();
    setVisible(host, false);
    return;
  }
  const evidence = request.identity_review;
  if (!evidence?.target_sha256 || evidence.target_sha256 !== request.target_sha256) {
    host.dataset.identityViewKey = "";
    host.replaceChildren();
    host.textContent = "The current stored source evidence is unavailable; no identity decision can be sent.";
    setVisible(host, true);
    return;
  }
  const viewKey = JSON.stringify([
    request.request_id,
    request.task_id,
    request.task_generation,
    request.target_sha256,
    evidence,
  ]);
  if (host.dataset.identityViewKey === viewKey && host.querySelector("#identityReason")) {
    // The same evidence is on screen: keep the reason the user is typing.
    updateIdentityStatus(host, request);
  } else {
    host.dataset.identityViewKey = viewKey;
    host.replaceChildren();
    if (identityDecisionLocked(request)) host.append(identityStateNote(request));
    host.append(identityEvidenceView(request, evidence), ...identityDecisionControls(request, evidence));
  }
  setVisible(host, true);
}

function identityDecisionLocked(request) {
  return !["queued", "decision_pending"].includes(request.status);
}

function identityStateMessage(request) {
  if (request.status === "decision_answered") {
    return "The desktop accepted this decision. The run will show when it has been applied.";
  }
  if (request.status === "decision_applied") return "This identity decision was applied to the run.";
  return "This identity review is no longer accepting a decision.";
}

function identityStateNote(request) {
  const state = document.createElement("p");
  state.className = "hint";
  state.dataset.identityState = "true";
  state.textContent = identityStateMessage(request);
  return state;
}

function updateIdentityStatus(host, request) {
  const locked = identityDecisionLocked(request);
  host.querySelector("#identityReason").disabled = locked;
  for (const button of host.querySelectorAll("button")) button.disabled = locked;
  const state = host.querySelector('[data-identity-state="true"]');
  if (!locked) state?.remove();
  else if (state) state.textContent = identityStateMessage(request);
  else host.insertBefore(identityStateNote(request), host.children[0]);
}

function identityEvidenceView(request, evidence) {
  const info = document.createElement("div");
  info.className = "citation";
  const heading = document.createElement("strong");
  heading.textContent = `Existing source · ${evidence.source?.tier || request.source_tier || "unknown tier"}`;
  const hash = document.createElement("p");
  hash.textContent = `Target SHA-256: ${evidence.target_sha256}`;
  const facts = document.createElement("pre");
  facts.textContent = JSON.stringify({ reference: evidence.reference, source: evidence.source, resolve: evidence.resolve }, null, 2);
  const previewLabel = document.createElement("strong");
  previewLabel.textContent = "Exact stored source preview";
  const preview = document.createElement("pre");
  preview.textContent = evidence.source_preview || "(empty source text)";
  const note = document.createElement("p");
  note.className = "hint";
  note.textContent = evidence.source_preview_truncated ? "Preview is limited to the first 24,000 characters. The full stored source was checked against the target hash." : "The full stored source is shown. Its bytes were checked against the target hash.";
  info.append(heading, hash, facts, previewLabel, preview, note);
  return info;
}

function identityDecisionControls(request, evidence) {
  const locked = identityDecisionLocked(request);
  const reasonLabel = document.createElement("label");
  reasonLabel.textContent = "Reason for the manual decision";
  const reason = document.createElement("textarea");
  reason.id = "identityReason";
  reason.rows = 3;
  reason.placeholder = "Describe what you checked in the stored source";
  reason.disabled = locked;
  const actions = document.createElement("div");
  actions.className = "button-row";
  for (const [action, text] of [["attest_identity", "Attest identity"], ["keep_unverified", "Keep unverified"]]) {
    const button = document.createElement("button");
    button.textContent = text;
    button.disabled = locked;
    button.addEventListener("click", () => submitIdentityDecision(request, evidence, action, reason.value.trim()));
    actions.append(button);
  }
  return [reasonLabel, reason, actions];
}

async function submitIdentityDecision(request, evidence, action, reason) {
  if (!reason) return setMessage("Enter a reason before submitting this manual decision.", true);
  try {
    const result = await native("identity_decision", {
      request_id: request.request_id,
      target_sha256: evidence.target_sha256,
      action,
      reason,
    });
    await refreshRequests({ silent: true });
    setMessage(result.message || "Decision queued for desktop validation.");
  } catch (error) {
    setMessage(error.message, true);
  }
}
