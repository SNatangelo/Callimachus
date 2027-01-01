/* Request details and the choice of the source a page is captured for. */
function setVisible(element, visible) {
  element.classList.toggle("hidden", !visible);
}

function labelMode(request) {
  if (request.mode === "identity") return "Identity review";
  if (request.mode === "task") return "Guided Fetch";
  return "Library capture";
}

function citationAuthors(authors) {
  if (typeof authors === "string") return authors.trim().replace(/\r?\n+/gu, "; ");
  if (!Array.isArray(authors)) return "";
  return authors.map(person => typeof person === "string" ? person.trim()
    : person?.name || person?.literal || [person?.given, person?.family].filter(Boolean).join(" "))
    .filter(Boolean).join("; ");
}

function citationText(citation) {
  if (!citation) return "";
  return [citation.title, citationAuthors(citation.authors), citation.year, citation.doi, citation.pmid, citation.pmcid, citation.arxiv_id, citation.isbn, citation.url, citation.raw_entry]
    .filter(value => value !== null && value !== undefined && value !== "")
    .map(String).join("\n");
}

function renderCitation(request) {
  const card = $("#citationCard");
  if (!request) {
    setVisible(card, false);
    return;
  }
  card.replaceChildren();
  const title = document.createElement("summary");
  title.textContent = request.mode === "task" ? "Parsed citation" : "Original citation";
  const body = document.createElement("pre");
  body.textContent = citationText(request.original_citation);
  card.append(title, body);
  setVisible(card, true);
}

function updateRequestTargetUi() {
  const target = $("#activeRequestSummary");
  target.replaceChildren();
  setVisible($("#requestCard"), !!selectedRequest);
  setVisible($("#saveToLibraryInstead"), guidedRequestId === null);
  $("#guidedDestinationLabel").textContent = ["task", "identity"].includes(selectedRequest?.mode)
    ? "Capture destination · Guided Fetch" : "Capture destination · Library";
  if (!selectedRequest) return;
  const label = document.createElement("span");
  label.className = "active-target-mode";
  label.textContent = labelMode(selectedRequest);
  target.append(label);
  const citation = selectedRequest.original_citation || {};
  const bibliography = selectedRequest.bibliography || {};
  const citationTitle = citation.title || bibliography.title || citation.raw_entry;
  if (citationTitle) {
    const title = document.createElement("strong");
    title.textContent = String(citationTitle);
    target.append(title);
  }
  const authors = citationAuthors(citation.authors) || citationAuthors(bibliography.authors);
  const year = citation.year || bibliography.year;
  if (authors || year) {
    const facts = document.createElement("dl");
    facts.className = "active-target-details";
    for (const [name, value] of [["Authors", authors], ["Year", year]]) {
      if (!value) continue;
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = name;
      detail.textContent = String(value);
      facts.append(term, detail);
    }
    target.append(facts);
  }
}

function renderGuidedDestinations() {
  const results = $("#guidedSourceOptions");
  results.replaceChildren();
  if (!guidedDestinations) return;
  const matches = CallimachusHandoff.searchGuidedSources(
    guidedDestinations.sources, $("#guidedSourceSearch").value,
  );
  const busy = changingDestinations.has(destinationTabId);
  $("#destinationLibrary").disabled = busy;
  for (const source of matches) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.dataset.guidedRef = source.ref_id;
    button.disabled = busy || source.can_select !== true;
    const title = document.createElement("strong");
    title.className = "guided-source-title";
    title.textContent = source.title || "Untitled source";
    const bibliographic = document.createElement("small");
    bibliographic.textContent = [
      source.authorText, source.year,
      source.can_select && source.requires_replacement ? "Replace existing text" : "",
    ].filter(Boolean).join(" · ");
    const availability = document.createElement("span");
    availability.className = "guided-source-availability";
    availability.dataset.tier = source.tier;
    availability.textContent = {
      fulltext: "Full text", abstract: "Abstract", none: "No text",
    }[source.tier] || "No text";
    button.setAttribute("aria-label", `${source.requires_replacement ? "Replace source" : "Add source"} · ${title.textContent} · ${availability.textContent}`);
    if (source.requires_replacement) button.title = "Replace the source when you confirm the capture";
    button.append(title, bibliographic, availability);
    results.append(button);
  }
  if (!matches.length) {
    const empty = document.createElement("p");
    empty.className = "hint";
    empty.textContent = "No matching sources.";
    results.append(empty);
  }
}

function renewAdoptedGuidedSession() {
  const sessionId = adoptedGuidedSessionId;
  if (!sessionId || guidedSessionRenewalInFlight) return Promise.resolve(null);
  guidedSessionRenewalInFlight = true;
  let renewal;
  try {
    renewal = privilegedMessage({ type: "ensure_guided_fetch_link", session_id: sessionId });
  } catch {
    guidedSessionRenewalInFlight = false;
    return Promise.resolve(null);
  }
  return renewal
    .then(result => {
      if (!sourceIdentityPinned && adoptedGuidedSessionId === sessionId) {
        if (result?.linked === true && result.session_id === sessionId) {
          setConnection("Connected", "connected");
        } else {
          setConnection("Could not verify Guided Fetch", "disconnected");
        }
      }
      return result;
    })
    .catch(error => {
      if (!sourceIdentityPinned && adoptedGuidedSessionId === sessionId) {
        setConnection(error?.message || "Could not verify Guided Fetch", "disconnected");
      }
      return null;
    })
    .finally(() => {
      guidedSessionRenewalInFlight = false;
      if (adoptedGuidedSessionId && adoptedGuidedSessionId !== sessionId) {
        renewAdoptedGuidedSession();
      }
    });
}

function adoptGuidedSession(sessionId) {
  adoptedGuidedSessionId = sessionId;
  if (guidedSessionRenewTimer === null) {
    guidedSessionRenewTimer = setInterval(
      renewAdoptedGuidedSession, GUIDED_SESSION_RENEW_INTERVAL_MS,
    );
  }
  renewAdoptedGuidedSession();
}

function clearAdoptedGuidedSession() {
  adoptedGuidedSessionId = null;
  if (guidedSessionRenewTimer !== null) clearInterval(guidedSessionRenewTimer);
  guidedSessionRenewTimer = null;
}

async function refreshGuidedDestinations(tabId, sequence) {
  if (!sourceIdentityPinned && sequence === requestRefreshSequence) {
    clearAdoptedGuidedSession();
    setConnection("Checking Guided Fetch", "pending");
  }
  if (destinationTabId !== tabId) {
    destinationTabId = tabId;
    guidedDestinations = null;
    $("#guidedSourceSearch").value = "";
    $("#guidedDestination").open = false;
    $("#guidedDestinationStatus").textContent = "";
    setVisible($("#guidedDestination"), false);
  }
  try {
    const result = await native("guided_sources");
    if (sequence !== requestRefreshSequence) return;
    const hasCurrentSession = typeof result?.session_id === "string"
      && !!result.session_id && Array.isArray(result.sources);
    const hasNoCurrentSession = result?.session_id === null && Array.isArray(result.sources);
    guidedDestinations = hasCurrentSession && tabId !== null
      ? { sessionId: result.session_id, sources: result.sources.map(source => ({
          ...source, authorText: citationAuthors(source.authors),
        })) }
      : null;
    setVisible($("#guidedDestination"), !!guidedDestinations);
    renderGuidedDestinations();
    if (hasCurrentSession) {
      // The worker maintains the run link after this panel closes.
      adoptGuidedSession(result.session_id);
      if (!sourceIdentityPinned) await renewAdoptedGuidedSession();
    } else if (hasNoCurrentSession) {
      clearAdoptedGuidedSession();
      if (!sourceIdentityPinned) setConnection("Extension ready", "ready");
    }
  } catch {
    if (sequence === requestRefreshSequence) {
      hideGuidedDestinations();
      if (!sourceIdentityPinned) setConnection("Could not check Guided Fetch", "disconnected");
    }
  }
}

function hideGuidedDestinations() {
  guidedDestinations = null;
  setVisible($("#guidedDestination"), false);
  renderGuidedDestinations();
}

async function changeGuidedDestination(refId) {
  const tabId = sourceTabId;
  const context = guidedDestinations;
  const source = context?.sources.find(item => item.ref_id === refId);
  if (tabId === null || tabId !== destinationTabId || !context || changingDestinations.has(tabId)
      || (refId !== null && source?.can_select !== true)) return;
  changingDestinations.add(tabId);
  const status = $("#guidedDestinationStatus");
  status.textContent = "";
  renderGuidedDestinations();
  try {
    let requestId = null;
    if (source) {
      const { request } = await native("guided_attach", {
        session_id: context.sessionId, ref_id: source.ref_id,
        replace_existing: source.requires_replacement === true,
      });
      if (request?.mode !== "task" || request.ref_id !== refId || !request.request_id) {
        throw new Error("Callimachus did not return a request for this source.");
      }
      requestId = request.request_id;
    }
    if (sourceTabId !== tabId) return;
    const reply = await privilegedMessage({ type: "set_tab_destination", tabId, requestId });
    if (!reply?.changed) throw new Error("The active tab changed. Choose the source again.");
    if (sourceTabId !== tabId) return;
    $("#guidedDestination").open = false;
    $("#guidedSourceSearch").value = "";
    await refreshRequests();
    await refreshPageMetadata();
  } catch (error) {
    if (sourceTabId === tabId) status.textContent = error.message || "Could not choose this destination.";
  } finally {
    changingDestinations.delete(tabId);
    if (sourceTabId === tabId) renderGuidedDestinations();
  }
}
