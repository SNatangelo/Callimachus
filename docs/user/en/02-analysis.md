# 02 — Analysis

The Analysis screen is where you choose the manuscript, set the evidence policy, and start or resume work.

## Choose a manuscript and mode

Drop a manuscript into the paper area or click it to browse. A run is for one manuscript; choose **New analysis** when you want to clear the current Analysis view and select a different one. Clearing the view does not remove the saved run from History.

Choose the verification mode that matches the evidence you want:

- **Standard** is the usual setting. It seeks full text and may use an abstract when full text is unavailable; the report preserves that limited scope.
- **Maximus** requires full text for semantic verification. If full text is missing, the citation remains unverified rather than being settled from an abstract.
- **Abstract** does not seek full text. It treats the title and authentic abstract as the final evidence scope.
- **Standard web** works like Standard and, when nothing else has found the full text, searches the web for it. It needs a Tavily or Mojeek key; until you add one in **Settings > Bibliographic services > Web search**, the choice stays disabled. After Verify it also looks for pages by others about the citations still unsettled; see [Results and History](05-results-and-history.md).

Choose **Options** to open the Analysis options drawer. It contains the verification mode, Jury 2 severity, and the available workflow choices. The drawer can be closed without changing a running pipeline.

The **Low**, **Medium**, and **High** Jury 2 severity setting controls how a rejection by the second judge is handled; stricter settings can leave more results uncertain. With **Low**, and with **Medium** when most attempts agree, a "Supports" or "Partial" from Jury 1 is accepted even though Jury 2 refuses its passages: the support counts as confirmed and a note reports the refusal. A contradiction whose passages were refused stays an unconfirmed proposal. With **High** the pair ends without a verdict. When the second judge fails or is not sure enough, every setting keeps the first judge's verdict as an unconfirmed proposal. It does not override source-identity or evidence checks.

## Select the model lanes

Select one or more models for **Jury 1**. Jury 2 is optional, and its model assignments are independent of Jury 1. Selecting or saving a model for one lane does not assign it to the other. The chooser shows each lane's selected models and readiness. Configure providers and models in [Settings and models](03-settings.md).

If no model is selected, a new run stops after resolving the bibliography. It does not start Fetch, Guided fetch, or Verify. This can be useful for an initial bibliography check, but it is not a full citation verification.

## Start, stop, or skip optional reviews

Press **Start analysis** to begin. The Analysis home screen checks only whether run files exist; selecting **Resume latest** performs the lookup for the most recently updated readable run. During an active run, the stop control requests a graceful stop. **New analysis** changes to **Stop and clear** while work is active; after the process exits, it clears the Analysis view while the saved run stays in History.

Two options can bypass human pauses:

- **Skip manual review of citations and bibliography** skips ambiguous citation/reference matching, footnote-source review, and reference-identity review after Parse.
- **Skip assisted Fetch and OCR** keeps automatic retrieval and verification, but waives pending manual Fetch and OCR work. A source needing an identity decision stays unverified; a PDF without extracted text cannot be assessed from its full text.

Leave these options off when you want to resolve the items yourself. See [Reviews and sources](04-reviews-and-sources.md) for the consequences and controls.
