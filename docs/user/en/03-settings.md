# 03 — Settings and models

Open **Settings** to change application-wide preferences and inspect the curated categories: **General**, **Bibliographic services**, **Acquisition**, and **Report integrity**. Provider credentials and model choices are configured in the Jury chooser. The available services depend on the app and your account.

To change the app language, open **Settings → General → Application language** and choose a language. The choice is saved automatically; restart Callimachus to apply it on the next launch.

## Configure a model provider

Open the Jury chooser from Analysis and select a provider. Its configuration form shows the settings for that provider. Enter values you already have, then select **Save configuration**. Provider settings are shared across Jury 1 and Jury 2: saving credentials does not assign the provider's models to either lane. Secret fields are masked in the window; storage depends on how Callimachus is launched, as described below.

A remote model provider may require an account, API key, paid plan, or permission. Callimachus cannot create those accounts or keys for you; obtain credentials from the provider and check its terms and costs before using it. The app’s **Check** button tests the configured provider and may contact it.

### Guided setup for native CLI accounts

In the Jury chooser, **ChatGPT** uses Codex CLI, **Claude** uses Claude Code, and the **Gemini** shortcut uses Antigravity (`agy`). To use Gemini CLI (`gemini`), open **Other providers → Gemini CLI**. The CLI and account check starts automatically for the three shortcuts. The catalog refreshes when available. **Discover models** refreshes the list without testing a model. Changing provider keeps running checks active and prioritizes the visible provider among pending checks.

The action button starts the indicated operation directly: **Install CLI**, **Sign in**, or **Update CLI**. Installation continues to sign-in when needed; updating rechecks the CLI and account. Progress appears on the button, and work continues if you change screen or close the Jury chooser. The official sign-in page opens automatically. When the provider requires a code, a small window offers **Copy code** or a field for the code returned by the browser. You complete the provider's authentication and confirmations yourself. If you close the code window, choose **Continue sign-in** to reopen the same operation. Cancel in that window stops the current operation; quitting Callimachus also stops its owned setup processes.

Callimachus does not create accounts or handle passwords or two-factor codes. Installation and updating require an internet connection and may need operating-system permissions. Availability depends on platform, CLI version, account and network; if the official route is unsupported, sign in through the provider's client and repeat discovery.

This account flow is separate from API setup. Use the API-service link to configure API keys and endpoints in their own form; native CLI cards do not ask for an API key. Sign-in and discovery do not assign models to either jury or prove that a model is usable. Select a model in the Jury table, then choose **Test model** for an explicit request through that CLI. This may consume a small amount of account quota and confirms only that model at that time; it does not certify a subscription or future availability. Opening a provider card, installing, updating and signing in do not automatically run this test. CLI credentials and browser sessions remain with their native clients and are not included in Callimachus API settings exports or backups.

For other providers, local model discovery remains separate: use the provider's check or discovery control after installing or starting it. A provider detected but marked unsupported for jury use cannot be selected as a verification model. Use **Other providers** to browse additional supported services.

### Privacy and model training

Each provider card, including API providers, shows a short data-training notice
and a privacy button. **Privacy** opens a documented account control;
**Data policy** or **Privacy help** opens the provider's policy or
instructions when no direct web control is available. Use the same account as
the configured provider. These notices describe public rules, not a check of
your current consent. Custom endpoints and model-routing services can have
different rules. See [Provider data use and training](../../reference/provider-data-training.md)
for the sources, conditions and review date.

## Settings storage and backups

The compiled desktop app saves API keys, tokens and passwords in the native OS vault:
Windows Credential Manager, macOS Keychain or Linux Secret Service. Non-secret
settings such as endpoints, model choices and contact email use `settings.conf`
in the user-data directory; `settings.defaults` is the bundled read-only inventory.
Other UI preferences may use separate files. If vault access fails, the app
reports an error and does not fall back to plaintext credential storage.

Source launches (`python run.py app`) retain local `.env` storage, including
plaintext API keys. Compiled apps ignore old `.env` files and do not migrate or
delete them automatically. Re-enter required credentials through the provider
form or Settings, then check the provider. Genuine process overrides take priority;
remove an override before editing that setting in the app.

**Temporary copies**, under General, deletes the saved answers of the bibliographic
archives and the texts already extracted from PDFs. The Library and finished
analyses are not touched; the next analysis takes longer.

Settings export/import is explicit. An export can include credentials; password
encryption is optional. Copying `settings.conf` alone does not copy vault entries.
Import replaces supported settings and sends imported secrets to the vault in a
compiled app. External CLI logins and browser sessions stay with their own clients.
See the [desktop package guide (English)](https://github.com/SNatangelo/Callimachus/blob/main/docs/user/en/09-desktop-packages.md#settings-and-credentials)
for data paths and legacy configuration behavior.

## Assign models to juries

The chooser displays selected-model counts by provider and a summary of the current Jury selections. Assign models independently: choose one or more models for **Jury 1**, and optionally choose a different set for **Jury 2**. Changing one lane does not change the other. Jury 2 severity is available in Analysis **Options**.

When you start or resume an analysis with Verify enabled, Callimachus checks the saved Jury settings and the available CLI prerequisites. If it finds a blocker, the message identifies the affected model when possible and tells you what to correct. Use **Test model** to confirm that a selected CLI model can answer. Quota, permissions and service availability can change during an analysis. With no selected model, a new run stops after Resolve.

The chooser's **Advanced** section contains settings such as context and reasoning configuration. These settings are shared by analysis runs and are not scoped to an individual model or Jury lane.

If the app requests a local signing key, open **Settings → Report integrity** and choose **Generate signing key**. This local key seals reports and is not shown in the interface. Compiled apps create or retain it in the OS vault; source launches use a signing-key file. Existing explicit file references keep their file-based behavior. This local seal does not provide the separate external integrity authority required for an audit-ready run.


### macOS: recovering access after an update

Callimachus opens without requesting Keychain passwords during its splash. If saved
API credentials need permission, the main window offers **Recover saved credentials**.
Choose **Confirm** to start native macOS requests, or **Cancel** to continue without
those credentials. In each native request, **Always Allow** remembers access for
this build; a self-signed update may need permission again. Denial stops recovery
and does not trigger repeated background requests. You can retry from General settings.

API keys for one profile share a single protected Keychain item, including the
secret report-signing key. When importing an older installation, macOS may ask once
for each old item; subsequent builds access the single combined item. Choose
**Always Allow** to remember authorization. A self-signed update may still require
one new grant. Only after verifying the copy does Callimachus remove the exact old
items it recovered; denied, changed or uncertain entries are preserved. Build
versions do not create separate copies. Ordinary settings and model selections
remain outside Keychain.
