/* Library matches and saves seen from the panel. */
function setPdfNotice(page, message, isError = false) {
  page.pdfNotice = { message, isError };
  if (activeBrowserPage === page) setMessage(message, isError);
}

function rememberLibrarySave(page, key, result, tier, metadata, sourceKind = "pdf") {
  if (!page) return;
  const abstract = tier === "abstract";
  page.librarySaveResult = {
    key,
    tier,
    sourceKind,
    kind: result.already_in_library ? (abstract ? "add" : "replace") : "saved",
    message: result.already_in_library
      ? (abstract ? "Already in the Library as an abstract." : "Already in the Library as full text.")
      : result.replaced ? "Full text replaced in the Library."
        : abstract ? "Abstract saved to the Library." : "Full text saved to the Library.",
    record: { title: metadata.title, first_author: metadata.authors?.[0]?.name, year: metadata.year },
  };
  setPdfNotice(page, "");
}

function showFinalizingLibrarySave(page, key, result, tier, metadata, source) {
  const savedMetadata = result.metadata || metadata;
  const savedTier = result.source_tier || tier;
  const tierLabel = savedTier === "abstract" ? "an abstract" : "full text";
  page.librarySaveResult = null;
  page.libraryOperation = {
    state: "success",
    title: "Capture already stored in the Library",
    detail: `${savedMetadata.title || "This document"} is already stored as ${tierLabel}.`,
    finalizingSavedContent: true,
    key,
    source,
  };
  setPdfNotice(page, "");
}

/* What the page shows after saveConfirmedLibrarySource; a page capture also names its source. */
function showLibrarySave(page, key, saved, tier, metadata, sourceKind, source = null) {
  if (saved.finalizing_saved_content) {
    showFinalizingLibrarySave(page, key, saved, tier, metadata, source);
  } else {
    rememberLibrarySave(page, key, saved, saved.source_tier || tier, saved.metadata || metadata, sourceKind);
  }
}

async function checkLibraryMatch({ retry = false, background = false } = {}) {
  const page = activeBrowserPage;
  if (!page?.loaded || (selectedRequest && selectedRequest.mode !== "library")) return;
  let metadata;
  try {
    metadata = metadataFields();
  } catch {
    page.libraryCheck = { invalidMetadata: true };
    updateRoleControls();
    return;
  }
  const key = JSON.stringify(metadata);
  const previous = page.libraryCheck;
  if (previous?.key === key && (!retry || previous.loading)) return;
  const quiet = background && previous?.key === key && !!previous.match;
  const lookup = { key, loading: true };
  if (!quiet) {
    page.libraryCheck = lookup;
    updateRoleControls();
  }
  try {
    lookup.match = await native("library_lookup", { metadata });
  } catch {
    lookup.failed = true;
  } finally {
    lookup.loading = false;
    if (quiet && page.libraryCheck === previous) page.libraryCheck = lookup;
    if (page.libraryCheck === lookup) {
      const receipt = page.librarySaveResult;
      if (receipt?.key === key && lookup.match && lookup.match.availability !== receipt.tier) {
        page.librarySaveResult = null;
      }
      if (page.libraryOperation?.finalizingSavedContent && page.libraryOperation.key !== key) {
        page.libraryOperation = null;
      }
      if (activeBrowserPage === page) updateRoleControls();
    }
  }
}

function librarySaveIntent(tier = selectedTier()) {
  if (selectedRequest && selectedRequest.mode !== "library") return {};
  const lookup = activeBrowserPage?.libraryCheck;
  if (!activeBrowserPage?.loaded) return {};
  if (lookup?.key !== JSON.stringify(metadataFields())) {
    void checkLibraryMatch();
    return null;
  }
  if (lookup.loading || lookup.failed) return null;
  if (tier !== "fulltext" || lookup.match?.availability !== "fulltext") return {};
  return lookup.match.replacement ? { replacement: lookup.match.replacement } : null;
}
