# 04 — Reviews and sources

An analysis can pause so you can check how text in the manuscript maps to a reference, or supply a source that automatic retrieval could not obtain. These pauses keep uncertainty visible.

## Review citations and bibliography

The Parse review window appears when there are items that need a decision. You can reopen it from Analysis or History with **Review citations and bibliography**. The window shows the original text and the available candidates.

For each item:

- Match a citation to the reference it actually cites, or leave it unresolved.
- Match a reference only to the claim associated with its citation; this assigns the relationship and does not itself verify that the source supports the claim. Leave an uncertain match unresolved.
- For footnotes, record whether it has no sources or enter separate source strings exactly as they appear.
- Correct a reference title or DOI only when you can confirm the correction. If identity remains ambiguous, keep it ambiguous.

Use **Resume analysis** to save the selected decisions and continue. **Review later** hides the window and leaves the run paused. Unsubmitted selections remain only in the current app session until you resume.

## Separate combined sources

In Analysis, select any source and choose **Split source**, including a source already linked to a claim. You can also open the same editor from the source detail or an orphan-matching review; in a citation review, **All sources…** lets you choose a source outside the suggested candidates. The action is available independently of automatic review warnings.

The first field contains the existing reference and the second is empty. Edit both fields and use **Add source** for additional works. Each field must contain a different, non-empty source; incomplete bibliographic details are allowed. For each displayed citation, select every applicable source or explicitly leave it unresolved. Selecting a source assigns a citation; it does not say that the source supports the claim.

Choose **Process** to submit the correction. The editor remains open until the analysis records the request, and it keeps the draft if submission fails. An active analysis applies it at a safe checkpoint. A completed analysis creates a linked child revision and keeps the original run and report. The affected sources and verification inputs are reprocessed while unaffected work continues or is reused where valid.

## Use Guided fetch

When a source needs manual retrieval or identity review, choose **Open Guided fetch** if that button is available. Select a source to compare its parsed and resolved details, acquired material, and preview.

Use **Open in Chrome** for the selected reference. This opens the source in the Chrome profile that has the extension. Open the Callimachus side panel from Chrome's toolbar. The illustrated guide appears once per run until you restart Callimachus. If the extension is missing, **Yes** starts setup and opens the Chrome Web Store listing, **No** opens the source, and **Don't ask again** suppresses the installation prompt.

While Fetch is paused, you can look for the full text of a source that already has an abstract or confirm a replacement. **Upload source…** lets you attach a local file to the selected reference. **Open in system browser** opens the source page for browsing. In Chrome, **Capture destination** lets you search the active run by title, author, year, DOI or text availability, or choose to save directly to the Library.

**Install extension** prepares Callimachus's desktop connection and opens the [Callimachus Chrome Web Store listing](https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk). On Windows, Callimachus may ask for administrator permission to install the extension. Confirm Chrome's activation prompt; if Chrome says the extension will be available at its next start, restart Chrome or choose **Add to Chrome** in the Store listing. If permission is cancelled, choose **Add to Chrome** in that listing to finish manually. On macOS, Callimachus requests installation for the current user and Chrome can ask for activation when it next checks the request. On Linux, Callimachus requests system authorization when needed, then requests Chrome to check for the extension at its next start. If graphical authorization is unavailable, choose **Add to Chrome** in the opened Store page. If you previously removed the extension, reinstall it with **Add to Chrome**. The extension connects by itself when you switch to Chrome with Guided fetch open, and reconnects the same way if you close Chrome or the panel. The extension shows as connected after it reaches the desktop app. **Reconnect** stays available if it does not connect.

You can save to the Library from Chrome with the Callimachus window closed. Among Chrome extensions, the connection accepts only the authorized Callimachus one; it starts its save component in the background without opening the interface. Success is confirmed after the save and any integrity checks complete. If the connection or integrity service is unavailable, the capture remains recoverable and you can retry.

Use **Text**, **HTML**, or **PDF** at the top of the panel, and select **Full text** or **Abstract**. Open the PDF in the browser or an embedded viewer before using **PDF**. A PDF you download from Chrome while the panel is open appears with its file name. Check the bibliography and confirm to save the PDF and metadata together. To attach other local files, use the Library in Callimachus. The sun or moon next to the logo switches the theme.

When you choose **PDF**, the panel also retrieves the bibliography on the viewer page. If the article page already read by the panel declares that exact PDF, the panel can carry over the article bibliography and your edits.

The panel checks the Library after reading the bibliography. A match shows the stored title, first author, year, and available content. For a work with an abstract or bibliography only, choose **Add full text**. If the work already has full text, choose **Replace full text**. The abstract is kept and prior analyses retain access to their original evidence.

The panel reads metadata for the first page you open it on. For a new tab or a new page in the same tab, choose **Retrieve metadata**. Returning to a tab restores your edits for its current page. Navigating that tab to another page replaces its draft.

After confirming a PDF, you can switch tabs and confirm a second Library capture. Each save keeps the PDF and metadata you confirmed on its page. Return to that tab to see its result.

In Guided fetch, the original citation stays read only at the top. The capture buttons retrieve metadata when needed. If Callimachus already resolved the source and queued a publisher challenge, the resolved details appear on the page opened for the task. Select **Use this capture** to send the source to the desktop. The desktop checks the captured file before staging it. You can open several sources and confirm them in any order because each browser tab keeps its own request.

The main fields adapt to the document type. For a book, they include publisher, edition, and ISBN when available. For a web page, they include the site name, URL, and local date of last access.

The extension and desktop show progress separately. A **pending** task is waiting for a source. A **staged** capture has passed the desktop file check and is ready for **Continue / skip remaining**. **Answered** means that button submitted the source to Fetch. **Applied** means Fetch recorded it against the task.

Callimachus keeps a captured file while it waits for you or for an open request. Thirty days after a capture is saved to the Library or applied to a run, the copy in the capture queue is deleted, provided that the Library or the run folder still holds the same file; otherwise it is kept. The file of a capture that you discarded or replaced, or that the app rejected on its own, is deleted thirty days afterwards, once its request is closed, whether or not another copy exists, so capture the source again if you still want it. An unfinished transfer is removed after 24 hours. The clean-up runs when you open Callimachus and when Chrome starts its connection, and the capture history stays.

For a pending identity decision, use the same **Open in Chrome** action and review the exact source shown by the extension. Choose **Attest identity** after checking the displayed evidence. To leave the identity unresolved, choose **Keep unverified** and give a reason. An unresolved identity remains unavailable for semantic verification. Complete required identity decisions before **Continue / skip remaining**.

If a PDF needs OCR, choose **Run OCR** to extract text from that PDF. You can instead choose **Continue / skip remaining** (shown as **Proceed / skip Fetch and OCR** while a PDF needs OCR) to continue with available sources after required identity decisions are resolved. Pending retrievals will be recorded as skipped, unresolved identities remain unavailable for semantic verification, and a PDF without OCR text cannot be assessed from its full text. The files are kept; no missing source text is invented.
