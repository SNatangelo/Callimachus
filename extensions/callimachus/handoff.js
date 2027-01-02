/* Pure activation selection: a new app handoff wins once; unchanged handoffs preserve the user's choice. */
const QUERY_WORDS = new Set("paper article source study the by from about on of in and del della di da su sulla sul per il la lo le gli e fonte articolo studio dell".split(" "));

function searchText(value) {
  return String(value || "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
}

function searchWords(value) {
  return searchText(value).match(/[\p{L}\p{N}]+/gu) || [];
}

function oneLetterApart(left, right) {
  if (left.length > right.length) return oneLetterApart(right, left);
  if (left.length < 5 || right.length - left.length > 1) return false;
  let offset = 0;
  let edits = 0;
  for (let index = 0; index < left.length; index += 1) {
    if (left[index] === right[index + offset]) continue;
    if (++edits > 1) return false;
    if (left.length !== right.length) {
      offset += 1;
      index -= 1;
    }
  }
  return true;
}

function searchGuidedSources(sources, input) {
  let query = searchText(input).trim();
  if (!query) return sources;
  const tierAliases = [
    [["abstract", "none"], /\b(?:no full\s?text|without full\s?text|senza (?:testo integrale|full\s?text))\b/u],
    [["none"], /\b(?:no text|without text|nessun testo|senza testo)\b/u],
    [["abstract"], /\b(?:abstract only|only abstract|solo abstract)\b/u],
    [["fulltext"], /\b(?:full\s?text|testo integrale|testo completo)\b/u],
  ];
  const tierMatch = tierAliases.find(([, pattern]) => pattern.test(query));
  if (tierMatch) query = query.replace(tierMatch[1], "");
  const identifier = query.match(/\b10\.\d{4,9}\/[^\s]+/u)?.[0];
  const doiCandidates = identifier ? [identifier, identifier.replace(/[.,;)]$/u, "")] : [];
  if (identifier) query = query.replace(identifier, "").replace(/https?:\/\/(?:dx\.)?doi\.org\//u, "").replace(/\bdoi\b/u, "");
  const terms = [...new Set(searchWords(query).filter(term => !QUERY_WORDS.has(term)))];
  return sources.map(source => {
    if (tierMatch && !tierMatch[0].includes(source.tier)) return null;
    if (identifier && !doiCandidates.includes(searchText(source.doi))) return null;
    const fields = [
      [searchWords(source.title), 6],
      [searchWords(source.authorText), 5],
      [searchWords(source.year), 4],
      [searchWords(source.doi), 3],
    ];
    let score = 0;
    for (const term of terms) {
      const year = /^\d{4}$/u.test(term);
      let best = 0;
      for (const [words, weight] of fields) {
        for (const word of words) {
          if (word === term) best = Math.max(best, weight);
          else if (!year && term.length > 2 && word.startsWith(term)) best = Math.max(best, weight - 1);
          else if (!year && oneLetterApart(term, word)) best = Math.max(best, weight - 2);
        }
      }
      if (!best) return null;
      score += best;
    }
    return { source, score };
  }).filter(Boolean).sort((left, right) => right.score - left.score).map(result => result.source);
}

globalThis.CallimachusHandoff = Object.freeze({
  searchGuidedSources,
  selectRequest(activeHandoff, previousRequestId, seenActivationToken) {
    if (!activeHandoff || typeof activeHandoff.active_request_id !== "string" ||
        typeof activeHandoff.activation_token !== "string" || !activeHandoff.activation_token) {
      return { requestId: previousRequestId || "", activationToken: seenActivationToken || "", changed: false };
    }
    const changed = activeHandoff.activation_token !== seenActivationToken;
    return {
      requestId: changed ? activeHandoff.active_request_id : previousRequestId || "",
      activationToken: changed ? activeHandoff.activation_token : seenActivationToken,
      changed,
    };
  },
  retainRequest(requests, requestId, snapshot) {
    const items = Array.isArray(requests) ? [...requests] : [];
    const live = items.find(request => request?.request_id === requestId);
    if (live) return { requests: items, request: live, retained: false };
    if (snapshot?.request_id === requestId && typeof snapshot.mode === "string") {
      items.push(snapshot);
      return { requests: items, request: snapshot, retained: true };
    }
    return { requests: items, request: null, retained: false };
  },
  taskCaptureLocked(request, capture) {
    return request?.mode === "task" && !!capture
      && !["pending_review", "rejected"].includes(capture.status);
  },
});
