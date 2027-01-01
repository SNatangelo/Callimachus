# Privacy and AI in Callimachus

Updated: 22 December 2026. Maintainer: Stefano Natangelo.

## What happens when you use the app

Callimachus processes documents you choose to check citations. Extraction and
bundled OCR run on your computer. Starting or resuming an analysis authorises
the configured online operations described below. Console commands can also
perform online operations; read this information before running them.

- Resolution and retrieval send bibliographic queries, titles, author names,
  identifiers and request metadata to scholarly registries, repositories and
  publishers. They receive your IP address; a configured contact email may be
  sent for API identification. Configured service credentials authenticate
  requests to their respective services. Key checks can contact those services
  when an analysis starts, including a references-only analysis.
- For references whose author is an organisation and that carry no URL (for
  example institutional reports), Resolve can search the web for the source. The
  query is the quoted title, the author name and the year. The search uses Tavily
  or Mojeek, and only when you have configured their API keys; without a key no
  web search is made. The first engine that answers ends the search; an
  engine that cannot answer is followed by the next one. Tavily receives the
  query in the request body together with your key; Mojeek receives the query and
  your key in the request URL. Each engine also receives your IP address and the
  request headers, and applies its own privacy policy.
  `CITATION_VERIFIER_SEARCH_BACKENDS` can change the engines and their order.
- In the `standard_web` mode only, when no other route has obtained the full text
  of a source, the app searches the web for it with Tavily or Mojeek, using your
  API key, and downloads the pages it finds. The search sends the title, first author
  and year of the source, not your manuscript. After Verify, the app looks in the
  same way, with the same three data, for third-party pages about sources that
  remain unread or whose abstract did not settle the citation, and opens the pages
  it finds; the sites that host them receive your IP address. To pick the passages
  about the source, the bibliographic data, the sentences of your manuscript that
  cite it and excerpts of those pages go to the AI provider you configured for
  Verify. When an AI agent drives the analysis from the command line, the agent can
  be asked to look for these pages instead: the request gives it the bibliographic
  data and the citing sentences, its searches follow the rules of the agent's
  provider, and the app opens each page it reports to check the quoted passage.
- Semantic Verify sends claims and source passages in prompts to the models and
  backends you select. These can include personal information present in your
  manuscript or sources. The backend can be a remote API, an authenticated
  external CLI, or a server you configure. Local LLMs are supported: when the
  selected model and inference server run entirely on your computer without
  forwarding requests, semantic prompts are not sent to an external model service.
  A server on your computer may itself forward requests. A credentialless backend
  is not a promise of local processing. Bibliographic searches and retrieval can
  still contact online services when semantic inference is local.
- One step of Semantic Verify does not follow your model selection. When several
  sources are cited together and at least one supports only part of the claim,
  Callimachus may ask whether they support it as a set. This always uses Claude Haiku through Claude
  Code on your computer, even if you selected only other providers or local
  models. If Claude Code is installed and signed in with your Claude account, it
  sends Anthropic the sentence with its surrounding text and the passages already
  selected from those sources. If Claude Code is not installed or not signed in,
  none of this is sent: the step is skipped, the verdicts on the single sources
  stand and the report says so. No setting turns this step off: to prevent it,
  sign out of Claude Code before the analysis.
- Guided Fetch opens external websites in a browser you provide. Those sites
  have their own privacy policies, cookies and authentication. Browser capture
  retains the source material you choose to supply. The capture queue deletes its
  copy of a file 30 days after you saved or applied that capture, if the Library
  or the run folder still holds the same file. It also deletes the file of a
  capture you discarded or replaced, or that the app rejected on its own, 30 days
  afterwards, once its request is closed and if the stored file is still the one
  recorded; this does not depend on another copy being held. Captures waiting for
  you and the capture history are kept. Unfinished transfers are removed after 24
  hours.

Provider retention, international transfers, model training, costs and account
requirements depend on the service and your agreement with it. Review its
privacy policy and endpoint before enabling it. Do not submit confidential,
personal or sensitive material without authority and the necessary consent.
Callimachus does not sell your documents or automatically send them to the
maintainer. No usage analytics or advertising service is built into the app.

## Update check

In the desktop packages published on GitHub (not source launches, Microsoft Store
or other packages) the app checks whether a newer version exists once at every
start, shortly after the window opens, and again when you press **Check for
updates** in the About window. Source launches and Microsoft Store builds never
run the check. The request is a plain HTTPS GET to
`https://callimachus.science/app/v1/latest.json` with a five-second timeout, no
redirects followed and the response capped at 1 KB. With the default HTTP profile
(`browser_like`) it sends these headers:
`User-Agent: Mozilla/5.0 (compatible; Callimachus/<version>; +https://callimachus.science)`
(`<version>` is the installed version; the `CITATION_VERIFIER_USER_AGENT`
setting can replace it), `Accept: application/json`,
`Accept-Language: en-US,en;q=0.9,it-IT;q=0.8,it;q=0.7`
(replaceable with `CITATION_VERIFIER_ACCEPT_LANGUAGE`), `DNT: 1`,
`Cache-Control: no-cache`, `Pragma: no-cache`, `Sec-Fetch-Dest: empty`,
`Sec-Fetch-Mode: cors` and `Sec-Fetch-Site: none`. No manuscript, reference, run
data, settings, credentials or contact email is sent. The site is hosted on
Cloudflare Pages, so Cloudflare and the site operator can see your IP address, the
User-Agent, the time and the requested path, as for any web request, and may keep
access logs under their own policies. No setting turns the check off in those
packages. If the check fails, the app shows nothing.
The returned file is only compared with the installed version; nothing is
downloaded or installed.

### Version checks for provider CLIs

For each provider CLI that is installed on your computer (the Codex, Claude Code
and Antigravity command-line tools you use for the Jury), the app also compares
the installed version, read by running the tool with `--version`, with the latest
version its vendor publishes. A CLI that is not installed is never checked. The
request is a plain HTTPS GET to one fixed address per vendor, on exactly these
hosts: `releases.openai.com`, `downloads.claude.ai` and
`antigravity-cli-auto-updater-974169037036.us-central1.run.app`. It has a
ten-second limit, follows no redirects and accepts at most 64 KB. No account
data, credentials, cookies, settings or document content is sent; the only
identifying header is the same `User-Agent` as the check above, resolved the same way: it
carries the installed app version (`Callimachus/<version>`) and the
`CITATION_VERIFIER_USER_AGENT` setting can replace it. The Antigravity address
also contains your operating system and CPU architecture
(`/manifests/<os>_<architecture>.json`, for example `windows_amd64`); the other
two addresses are the same for everyone. The vendor can see your IP address, the
`User-Agent`, the time and the requested path (so, for Antigravity, your
operating system and architecture), as for any web request, and may keep access
logs under its own policies.

The check runs in the background after the window opens, at most once every 24
hours for each provider (before contacting the vendor the app checks that it can
save the time of the check, and skips the check if it cannot; the time is
recorded once the vendor has answered), and again right away when a CLI reports that it
needs an update. If you are offline or the answer is not valid, the app shows nothing and
tries again at the next start or after 24 hours. When a newer version exists, the
app shows a notice with **Update now** and **Later**. **Later** hides that
version for seven days. Nothing is downloaded or installed unless you click
**Update now**, and there is no setting that updates a CLI automatically. The
update itself is run by the vendor's own tool, under the vendor's terms. The
times of the last checks and the postponed versions are kept in a small file
(`cli_update_checks.json`) in your local data directory.

## Local storage and security

Your configuration, acquired sources, OCR text, prompts, model responses,
decisions, reports and Console logs can remain in your local data directories.
Native installations normally use `%LOCALAPPDATA%/Callimachus` on Windows
(`%USERPROFILE%/Callimachus` for the Microsoft Store package, which uninstalling
does not remove),
`~/Library/Application Support/Callimachus` on macOS and
`~/.local/share/Callimachus` on Linux; custom directories can override these
paths. Resolver caches and invalid
credential fingerprints may also be stored separately. In the desktop guide,
see Settings and models, Results and History, and Quick start.

The compiled desktop app stores saved API keys, tokens, passwords and its generated
local report-signing key in the current user's native OS vault: Windows Credential
Manager, macOS Keychain or Linux Secret Service. Vault failures produce an error,
without a plaintext fallback. Non-secret settings, including endpoints, model
choices and contact email, use `settings.conf`; the bundled read-only inventory
is `settings.defaults`. Non-secret does not mean non-personal. Genuine process
overrides and existing explicit signing-key-file references retain their behavior;
external CLI clients and browsers manage their own logins and sessions.

Source launches continue to use `.env` or `.env.local`, where configured API
keys are plaintext. Compiled apps ignore legacy `.env` files, without automatic
migration or deletion; credentials must be configured explicitly. Masking a field
is only a display control. Settings backups can include credentials and are
encrypted only when password encryption is chosen at export. Run artifacts and
HTML exports are not encrypted by Callimachus. Native vault storage does not
protect every local file or isolate secrets from the running application. See
[Desktop settings and credentials (English)](https://github.com/SNatangelo/Callimachus/blob/main/docs/user/en/09-desktop-packages.md#settings-and-credentials-in-20).
Protect your account, files and backups with operating-system access controls
and disk encryption. Ordinary service requests use HTTPS;
custom endpoints and external tools follow their own configuration. Do not
configure an untrusted or unencrypted remote endpoint for sensitive data.

## Your controls

Choose providers and credentials in Settings and select the juries in Analysis.
To avoid semantic-model transmissions, select no LLM: the new run stops after
Resolve. This still uses online bibliographic services. To withdraw permission
for an active analysis, press Stop; requests already sent cannot be recalled.
Do not start or resume another online operation until you wish to authorise it.
Remove credentials or change providers in Settings before future operations.
An existing paused run may retain its earlier configuration; check before resuming.

Inspect History, the run directory and Console to access your stored information.
Delete unwanted runs and reusable cache entries through the app; delete remaining
local configuration, logs, external caches and backups yourself when no longer
needed. There is no automatic retention deadline. Ask each external provider
directly about deletion of material it received. Uninstall behavior depends on
the package and does not erase provider records or exported files.

Public export removes unnecessary source text, but retains claims, evidence,
decisions, bibliographic information and the AI summary, which is written from
the complete manuscript. Review the resulting HTML for personal
information and publication rights before sharing it. Export does not publish it.

## Generated content and reporting

LLM verdicts and explanations are generated dynamically and may be mistaken or
inappropriate. Deterministic grounding checks constrain evidence; they do not
guarantee that generated explanations are correct or safe. This is a research
tool, not medical, legal or other professional advice.

Use **Info → Report AI content** or
[contact the maintainer through GitHub](https://github.com/SNatangelo/Callimachus/issues/new)
to report inappropriate generated content, privacy concerns or application issues.
This opens a form in your browser; nothing is submitted automatically. GitHub
issues are public: include only a minimal, sanitised description you choose to
share, never API keys, private manuscripts or complete run archives. GitHub's
privacy policy applies to submissions. The maintainer reviews reported concerns
and can correct or disable affected generation behavior; existing local reports
are not remotely changed. A GitHub account is needed to submit an issue.

