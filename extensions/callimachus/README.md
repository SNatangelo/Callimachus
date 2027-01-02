# Callimachus Chrome extension

Install [Callimachus from the Chrome Web Store](https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk).
The desktop app's **Install extension** action prepares its native messaging
connection and opens the Store listing. On Windows, Callimachus may ask for
administrator permission to install the extension; confirm Chrome's activation
prompt or choose **Add to Chrome** in the listing. If Chrome says the extension
will be available at its next start, restart Chrome or finish with **Add to
Chrome**. On macOS, Callimachus requests installation for the current user; confirm
activation if Chrome asks when it checks the request. On Linux, Callimachus requests system
authorization when needed and requests Chrome to check for the extension at its next start.
If graphical authorization is unavailable, choose **Add to Chrome** in the opened
listing. If permission is cancelled, choose **Add to Chrome** from the listing to
finish manually. If you previously removed the extension, reinstall it with
**Add to Chrome**. Then open Guided Fetch in Callimachus and return to Chrome: the
extension connects by itself, without a click on its toolbar icon.

During Guided Fetch, the desktop's green connection box appears only after
the extension confirms the current analysis session. Use **Reconnect to Fetch**
in Callimachus if the connection needs to be restored. A confirmed connection
is separate from the result of saving or applying an individual source.

After connecting, the extension maintains the current Fetch link in its
background worker. Closing the capture panel or switching tabs does not close
that link. The worker verifies the active Fetch session when reconnecting and
stops maintaining the link when that session ends.

The extension also links to an open Guided Fetch without its panel. It checks
when Chrome starts, when the extension is installed or updated, when a Chrome
window gets focus, and when a tab is created, activated or finishes loading.
If no Guided Fetch is open, it closes the native connection at once and checks
again after an event at most once a minute. The limit is fifteen seconds when
Chrome gets the focus back after it reported that none of its windows had it,
as when you return from another program. These checks open nothing and send no
page address. When the Guided Fetch window closes, the connection closes
within about ten seconds, and its native host exits. Ten seconds after a
confirmed connection ends this way, the extension checks once more without
waiting for an event, in case the desktop app was only busy.

The extension's connection page shows the connection status and tells you when
to return to Callimachus. A ready native connection and a confirmed connection
to the current Guided Fetch are shown separately.

For Guided Fetch, click **Open in Chrome** beside the source in Callimachus.
Click the Callimachus toolbar icon on the source tab when ready to capture.
Chrome gives Callimachus temporary access to that tab. The panel is visible
only in the tab where you opened it and comes back when you return. You can
open several sources and confirm them in any order. A source opened from
Callimachus stays associated with its tab through redirects, even before you
open the extension. The panel brings up its parsed citation automatically.
For a separate tab opened on your own, or an ambiguous association, choose the
reference from **Capture destination**.
On a different site, click the toolbar icon again to grant access, or choose
**Allow on all sites** in the panel to let Chrome give the extension this
optional access once; pages are still read only when you use the panel. If you
close a tab, open the source again from Callimachus.
**Open in system browser** opens the page on its own.
Choosing **Text**, **HTML**, or **PDF** also retrieves the page's bibliographic
metadata when needed. Select **Use this capture** to send the selected text or
HTML to Callimachus. You can retry a rejected source from the same Guided Fetch
tab.

For ordinary web pages in Guided Fetch, generic page metadata is not copied
into the bibliography. The cited bibliography stays in the editor; missing
fields can remain blank or be edited manually. The captured page URL is kept
separately as source provenance. Structured publication metadata and standalone
Library capture retain their existing behavior.

If the DOI of the page differs from the DOI of the citation, for example on the
page of a preprint, the panel shows both DOIs and asks you to tick **Use it for
this citation anyway** before the capture can be sent. The confirmation covers
only that capture, and the desktop does not ask about the DOI again. The citation
keeps its own details, and only the fields you edit are attached.

For PDFs in Guided Fetch, generic viewer fields are ignored. When no publication
metadata is associated with that PDF, citation details remain visible for
reference and only bibliographic fields you edit are attached to the capture.
These details are optional; the file still passes the normal validation, and the
original citation and its findings remain available in the analysis.

While Guided Fetch is open, **Capture destination** lets you select a source
from the run on any web tab, including when Chrome cannot match a tab to one
source automatically. Each result shows **Full text**, **Abstract** or
**No text**. Search locally by title, author, year, DOI or availability, for
example `Rossi 2022 without full text`. Selecting a source with an existing
capture prepares a replacement for confirmation. Choose **Save to Library**
to leave the run out of the capture.

For standalone Library capture, use the Callimachus toolbar action in Chrome.
The panel reads bibliographic metadata on the initial Library page and when
you start a capture. Use **Retrieve metadata** to review a new page without
capturing it.
Choose **Text**, **HTML**, or **PDF**, then **Full text** or **Abstract**. Confirm
a detected PDF to submit it with the displayed metadata. HTML captures keep
the rendered document and show its visible text in the preview.

When an embedded PDF viewer is on another site, open the PDF or viewer in
its own tab and click the Callimachus icon there. You can also download the
PDF in Chrome with the source panel open, then confirm the detected download.
For a direct HTTP(S) URL whose path ends in `.pdf`, **PDF** downloads that exact
current tab URL after you click it. The file is offered for confirmation only
after Chrome completes it with a PDF MIME type, and it still passes normal
validation before use. PDF links in HTML pages are not downloaded automatically.
Generic viewer titles do not replace the Guided Fetch bibliography. The **i**
buttons beside section headings explain the controls.

The extension pages use native messaging for the desktop connection. Page
scripts and web content cannot send task, Library, or identity decisions.
