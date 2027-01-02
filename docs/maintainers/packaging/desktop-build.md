# Desktop packaging

GitHub Actions builds the published desktop packages; the Microsoft Store package is
built locally by the maintainer. [Release channels](release-channels.md) describes
both procedures and how each one is updated.

## Mandatory dependency security gate

Every desktop build audits the actual Python environment, including transitive
and build dependencies, before freezing. Portable ZIP/TAR, MSIX and NSIS packaging also verify the
frozen distribution's recorded file hashes and runtime inventory, then repeat
the audit before repackaging. An old cache or a previous passing report is not a
substitute for a current check.

The gate uses pinned `pip-audit` in a separate build-only environment and queries
the Python Packaging Advisory Database through PyPI. Known vulnerabilities with
a published fix block packaging; findings without a fix remain visible in the
report. Missing packages, skipped checks, malformed responses, service outages
and timeouts fail the gate. The auditor is not added to the shipped runtime.

Run the same check without building:

```sh
python packaging/dependency_audit.py --report build/security-audit/check.json
```

Update affected requirements and release constraints to a compatible fixed
version, run regressions, and rerun the audit before building. The gate never
changes pins through `--fix`, silently ignores advisories, or merges dependency
updates. Dependabot is configured to propose security updates and patch-version
updates; its configuration becomes active on the repository's default branch.
Custom/native pins still require review and qualification. The scan covers
installed Python distribution metadata; private vendored copies and native
components require upstream qualification as well. The pip bootstrap explicitly
checks its vendored certificate bundle. These checks do not replace interpreter
or OS security updates, or detect vulnerabilities that have not been reported.

### Pillow native Brotli qualification

Pillow 13.0.0 fixes the image-decoder advisories, but its upstream wheels still
bundle Brotli 1.2.0. The release therefore also requires Brotli 1.2.1 inside
Pillow; a clean Python-package advisory report alone is insufficient.

After installing runtime requirements, Linux and macOS builders run:

```sh
python packaging/prepare_pillow.py --install
```

Run the Linux repair on the Ubuntu 22.04/glibc 2.35 baseline. macOS builds retain
the application's 14.4 deployment target and native architecture. The helper
verifies the upstream wheel and source hashes, replaces the actual decoder and
common libraries with Brotli 1.2.1, rewrites their native dependencies, regenerates
wheel RECORD and binds the native binaries and license in a portable receipt.
It preserves the other upstream Pillow codecs. The install also checks native
loading and an image round-trip.

Windows uses a qualified source-built wheel, because its bundled Brotli is
statically linked and cannot be repaired by replacing a shared library:

```sh
python packaging/prepare_pillow.py --wheel path/to/qualified-pillow.whl --install
```

The wheel must carry `callimachus-pillow-native-security.json` in its dist-info,
with the actual source archive, component version, license and native binary
hashes. `security-source-inputs.json` distinguishes the Python Brotli source
archive from the Google native source archive. Qualification runs before
installation and the build gate checks the installed receipt again. Missing,
tampered or unqualified native provenance blocks packaging. Keep completed
qualified wheels and their source/tool receipts for reuse; rebuilding unchanged
Qt or PySide is unnecessary.

## Maintainer build procedure

Update this procedure in the same change as a packaging fix. Use the current
versioned scripts and constraints; a successful old binary or a private temporary
build directory is not a substitute for the recipe. PyInstaller remains the
desktop packager.

Before any pip network operation, run `python packaging/bootstrap_pip.py` with
the interpreter that will perform the installation. It verifies the pinned pip
wheel over normal HTTPS, checks its size and SHA-256, installs it offline, and
confirms its vendored certificate bundle is current. Release constraints pin
certifi 2026.11.20, pip 26.3.1, setuptools 84.2.1, wheel 0.48.0 and NumPy 2.5.5
(the Store also builds NumPy 2.5.5 from source). The macOS
PySide requirements overlay, cryptography build constraints and the Store
native recipes use the same setuptools and wheel pins; preserve the original
native build receipts as historical records.
On macOS, the bootstrap explicitly loads the OS-provided `/etc/ssl/cert.pem`:
Python.org's `Install Certificates.command` creates the certifi trust link later
and itself needs a secure pip connection. If that system CA file is missing or
invalid, bootstrapping stops before downloading or installing anything.

### Reuse native dependencies before rebuilding them

Keep verified native artifacts in a persistent workspace `build-cache` outside
throwaway source checkouts. Save the installed Qt development prefix, completed
Shiboken/PySide wheels, original source/tool archives, source-patch hashes,
dependency freeze, compiler/SDK information and qualification receipts. Record
per-file and archive hashes and preserve any original paths or drive aliases
needed by generated build trees. Cache snapshots must exclude credentials,
personal settings, `.env` files and run data.

Reuse requires matching platform and architecture, supported OS baseline,
Python ABI, Qt/PDF/PySide versions, build options, compiler/SDK, source patches
and selected runtime framework. Verify the recorded hashes before installation
or reuse. An application-only Python or GUI change does not invalidate those
unchanged native dependencies: freeze the new application against the preserved
runtime instead of rebuilding Qt and PySide. Run the relevant application tests,
frozen smoke tests and final binary/runtime audit for every new package.

Keep a completed Qt-only prefix separate from pending PDF/binding components;
label it built rather than fully runtime-qualified until qualification passes.
Preserve candidate wheels in a separate pending area until their metadata,
contents and runtime checks pass; only then mark them qualified for release
reuse. Never merge incomplete build outputs into a qualified environment.
If inputs change or relocation cannot be verified, create a new cache generation
without overwriting the earlier known-good artifacts. Routine cleanup of old
application packages must preserve the native cache and its protected inputs.

### Source, tools and supported systems

Build a committed revision in a clean Git checkout, keeping a separate checkout
for tests that create local artifacts. Retain `git rev-parse HEAD`, the dependency
freeze, build metadata, test results and artifact hashes. Do not copy a personal
`.env`, credentials, user settings or real run data into either the bundle or a
source archive used for a build. Set the application and package versions for
the release being prepared, keeping their metadata consistent.

Derive transferred-source hashes from the committed Git contents, not a Windows
working copy whose text files may still contain CRLF. Verify the complete file
set, revision and clean native checkout before the build.

| Target | Required qualification |
|---|---|
| Windows x64 | Windows 10 1809/build 17763 or newer; CPython 3.13.15; qualified native CRT |
| Linux x64 | Build and test on Ubuntu 22.04/glibc 2.35, or a demonstrated equivalent |
| macOS | macOS 14.4 minimum; build natively for the package architecture; audit every Mach-O dependency |

Use the Qt/PySide/Shiboken and separate PDF/WebEngine versions selected by
`packaging/release-constraints.txt`. Qt 6.12 is approved on all three systems.
Do not reintroduce 6.11.3 to address a build inconvenience: its nested-layout
ownership defect can leave destroyed layout items registered in Shiboken
(upstream PYSIDE-3469). Do not qualify a package using tests that monkeypatch
Qt's virtual `itemAt` methods: that instrumentation can itself create stale
wrappers during native layout removal.

Create a dedicated environment with the qualified CPython, then install from
the repository root. `packaging/release-lock.txt` pins every runtime and build
dependency, transitive ones included, with the sha256 of each published wheel,
for all four release targets; pip refuses any file whose hash it does not list:

```sh
python -m pip install --only-binary=:all: --require-hashes -r packaging/release-lock.txt
python -m pip check
python -m pip freeze --all
```

The release workflow installs its verified Windows Pillow and Intel macOS
cryptography wheels before this step; they already satisfy their pins and pip
keeps them. After changing a requirements file or `release-constraints.txt`,
regenerate the lock with uv from the repository root, using the command in the
lock's header, and commit both files: `tests/test_release_lock.py` fails when
they disagree. The isolated pip-audit tool that `packaging/dependency_audit.py`
installs comes from its own lock, `packaging/audit-tool-lock.txt`, resolved for
every Python that runs the audit (3.10 to 3.13); regenerate it the same way after
changing `AUDITOR_VERSION` or `release-constraints.txt`. A tool venv is reused
only when it records the SHA-256 of that same lock; any other venv, such as one
left by an older build, is rebuilt empty before the install.

On a Windows Store builder, use the retained native Python/CRT procedure under
`packaging/store/native-recipes/` and the
[Store submission contract](../../deployment/microsoft-store.md). Do not substitute
DLLs from the developer PC for the selected Microsoft VCLibs framework. Audit
the actual packaged PE imports against that framework after a Qt update.

For local builds, require at least 7 GiB of free host RAM before starting and
stop the owned build process group if available RAM falls below 4 GiB. Keep
temporary files and caches inside the task workspace. Build sequentially:
macOS, shut down its VM, Linux, shut down its VM/WSL, then Windows. Do not shut
down an environment while its tests or artifact transfer are still running.

### Windows Sandbox crash evidence

Before launching a test package in Windows Sandbox, configure guest-only WER
`LocalDumps/Callimachus.exe` to write full user-mode dumps (`DumpType=2`) into
a writable host-mapped evidence folder. Use a unique session folder, verify
write access as the interactive guest user, and keep the host's WER settings
unchanged. The host kernel/VM dump collector does not collect application crashes.

Wait until each dump is no longer open for writing before preserving its original
bytes and recording its size and SHA-256. Retain a verified copy outside any
WER rotation folder; a guest-local or temporary WER file may disappear before
collection. Verify this mechanism with a separately named synthetic crash
fixture and label those results separately from real application crashes. Do not
upload dumps or include them in release artifacts: they can contain process memory.

### Persistent macOS signing and Keychain access

Use one persistent signing certificate and private key across updates. Set
`CALLIMACHUS_MACOS_SIGNING_IDENTITY` to the certificate's 40-digit SHA-1
fingerprint. PyInstaller signs nested code with that identity; the final reseal
regenerates the designated requirement rather than retaining an ad-hoc hash.
Keep `science.callimachus.desktop` stable. Back up the signing identity securely:
recreating a certificate on every build loses continuity even if its name matches.

A Developer ID subscription is not required to publish archives on GitHub.
A persistent self-signed identity keeps the certificate-based designated requirement
stable, but does not guarantee prompt-free Keychain updates: the legacy Keychain
also partitions self-signed clients by their changing code hash. Do not promise
that a one-time grant survives every rebuild. Self-signing does not satisfy
Gatekeeper or provide Apple notarization. Document the initial **System
Settings → Privacy & Security → Open Anyway** approval for a downloaded,
non-notarized build. Do not instruct users to disable Gatekeeper or give every
application access to their Keychain. Only the build machine needs its local
certificate approved for code signing; do not install private keys on user Macs.

Unsigned/ad-hoc diagnostic builds require the explicit opt-in
`CALLIMACHUS_MACOS_ALLOW_ADHOC=1`. They cannot qualify Keychain access after an
update. The workflow uses this opt-in only for disposable pull-request artifacts.
For a self-signed certificate also set `CALLIMACHUS_MACOS_SELF_SIGNED=1` on the
builder. That explicit mode supplies only the library-validation exception needed
to load the bundled Python/Qt libraries without an Apple Team ID. It does not
change Keychain authorization or system-wide security policy. Native qualification
must still execute the complete frozen smoke suite; ad-hoc success is insufficient.

For signed manual/tagged GitHub builds, configure the encrypted PKCS#12 identity
in `CALLIMACHUS_MACOS_CERTIFICATE_BASE64`, its password in
`CALLIMACHUS_MACOS_CERTIFICATE_PASSWORD`, and its fingerprint in
`CALLIMACHUS_MACOS_SIGNING_IDENTITY` repository secrets. For a self-signed
certificate, additionally set the repository variable
`CALLIMACHUS_MACOS_SELF_SIGNED=1`. The runner imports it into a temporary build
keychain, approves only code-signing policy there, and removes the keychain after
packaging. No private identity belongs in Git or a distributed app.

Qualify upgrades with two separately launched frozen bundles whose binary/signature
hashes differ and whose complete designated requirements match without `cdhash`.
The existing package self-test has an opt-in synthetic Keychain fixture controlled
by `CALLIMACHUS_PACKAGE_KEYCHAIN_PHASE=create|check|recover|gui|delete` and a fresh UUID in
`CALLIMACHUS_PACKAGE_KEYCHAIN_ID`. It uses only `Callimachus.PackageSmoke`, never
real Callimachus credential items. Run create in A, check with a cold process in
A and B. If B needs authorization, `check` must fail promptly without UI;
only an explicitly initiated `recover` phase may request native consent. Then
repeat cold `check` in B, and delete using the authorized app. `check` uses a native read that
forbids authentication UI: a permission prompt requirement fails the test rather
than being hidden or automatically approved. Also qualify refusal/Cancel with a
usable GUI and no repeated background authorization attempts. Normal smoke runs
leave this fixture off and never contact a personal Keychain.

Follow the [synthetic A/B and desktop recovery procedure](macos-keychain-qualification.md)
for the exact build pair being distributed. Preserve the outcomes and limits
with its build receipts; an older pair does not qualify a new binary.

Ordinary reads suppress both the modern authentication-UI flag and the legacy
Keychain interaction flag. The latter is process-wide: restore its previous value
in `finally` and serialize quiet reads with interactive reads and writes. GUI workers
share authorized values for that desktop lifetime; denial never triggers automatic
retries. Recovery is optional and starts only after the main window is visible.

macOS uses one `Callimachus / <profile>:CREDENTIALS_V1` item per profile, containing
only classified secrets. The JSON binds its schema, service and profile. Legacy
`<profile>:<setting>` entries are read only as needed and consolidated only after
explicit recovery consent. Preserve newer aggregate values and deletion tombstones;
import fills only missing names under the writer lock. Verify the new item before
removing any old one. Reads, updates, rollback and cleanup bind to persistent item
references: class/service/account matching alone must never update or delete every
namesake across Keychains. No label-based scanning or cleanup is permitted.

Native tests require `CALLIMACHUS_RUN_NATIVE_KEYCHAIN_TESTS=1` and an explicitly
selected owned keychain in `CALLIMACHUS_NATIVE_KEYCHAIN_PATH`. Test queries are pinned
to that keychain without changing the system search list; fixture names are fixed to
`Callimachus.PackageSmoke` and UUID profiles. No personal login items are accessed.
The **native_macos_fixture** option of a manual **Desktop packages** run executes the
fixture in a temporary keychain that is removed afterwards.

For native SSH builds, unlock the dedicated build keychain in the same foreground
security session that runs codesign/PyInstaller. Unlocking in a previous SSH session
and then launching a detached build can fail with `errSecInternalComponent`. Keep
its password in protected local storage, transmit it only through stdin, and never
write a private identity or password to logs, source manifests or app resources.

### macOS 14.4 binding preparation

The official PySide 6.12 wheels alone did not qualify the Intel macOS 14.4 target:
the affected binding binaries declared a newer minimum. Keep the application
minimum at macOS 14.4 and use the audited source-built bindings on both native
architectures. The unmodified `pyside-setup-everywhere-src-6.12.1.tar.xz` source
archive has SHA-256:

```text
0aa1cc6fccad1a3d326c01a793597d2c7cc9c81a9da2c2dd37e5d0bab04f2300
```

The release workflow prepares the application runtime on its ephemeral
GitHub-hosted macOS runner with `packaging/macos/prepare_runtime.sh`. The CI-only
helper downloads the fixed-hash Python.org universal2 CPython 3.13.15 installer,
verifies its size and Python Software Foundation installer signature before
installation, checks the interpreter and framework architecture/minimums, then
creates the application environment under `RUNNER_TEMP`. It installs the
`certifi` version pinned in `packaging/release-constraints.txt`; a separate
workflow step confirms that standard-library HTTPS uses that CA bundle and
successfully verifies a Python.org TLS connection. The helper records runtime
provenance and does not modify a local Mac.

After installing the application dependencies, the workflow uses
`packaging/macos/prepare_bindings.sh` with native CPython 3.10.11 as a build-only
interpreter and the verified CPython 3.13.15 application runtime. The helper
rejects an unsupported architecture and checks that the build interpreter's
`MACOSX_DEPLOYMENT_TARGET` is no newer than 14.4 before compiling. It uses pinned
PySide source and tool inputs, builds the ten audited binding files for the
runner architecture, and records their hashes. It verifies architecture,
Mach-O deployment minimums, RPATHs and signatures; the official `QtPdf` and
`QtPdfWidgets` binaries remain unchanged and their hashes are checked.

The helper then imports the overlaid modules with application Python, opens a
synthetic one-page PDF through `QPdfDocument` and `QPdfView`, and verifies that
loaded Qt frameworks resolve from the application runtime. The workflow restores
the application Python path and roots after setup-python installs the build-only
interpreter. Each macOS platform artifact includes binding-build and runtime
provenance JSON files with SHA-256 sidecars. The normal package tests, frozen
smoke checks and final binary/signature audit remain required; a 14.4 binary
minimum checked on a newer Mac is not a test on macOS 14.4 itself.

For a fresh native binding build outside the workflow, set `BUILD_PYTHON` to a
native CPython 3.10.11 executable and `RUNTIME_PYTHON` to the verified application
CPython 3.13.15 executable, then run on macOS:

```sh
BUILD_PYTHON="/path/to/python3.10" RUNTIME_PYTHON="/path/to/python3.13" \
  bash packaging/macos/prepare_bindings.sh
```

Do not package the build-only Python, its sysconfig paths, or its temporary
toolchain. Repeat the qualification when Qt, the compiler, source bindings, PDF
bindings or application Python changes; do not silently reuse an old overlay.

The macOS build venvs install only from hash locks, transitive dependencies
included: `packaging/macos/aqt-tool-lock.txt` (Qt SDK download and CMake/Ninja
tools, application Python), `packaging/macos/pyside-build-lock.txt` (PySide
source build, Python 3.10) and `packaging/macos/cryptography-build-lock.txt`
(Intel cryptography source build). A distribution without a matching hash fails
the install. Each lock's header holds the `uv pip compile` command that made it
from the `.in` file beside it, resolved for macOS with `--python-platform`. The
aqt and PySide locks resolve to the same pins and hashes on both architectures;
the cryptography lock is for Intel only, the one architecture that builds it.
The PySide lock is
compiled from `packaging/macos/pyside-build-requirements.txt`, a byte-for-byte
copy of the requirements overlay, and `prepare_bindings.sh` stops if the overlay
it renders differs from that copy. `tests/test_macos_build_locks.py` fails when a
lock disagrees with its inputs, the release constraints or the pinned tools.

### Tests, freeze and artifact checks

For binary-inspection commands whose output is parsed, explicitly set
`LC_ALL=C` (for example, when reading `readelf -h`). Do not classify an unknown
architecture from a translated field label as a binary incompatibility; retain
the failed audit and repeat it with a fixed output locale.

Run the package contracts selected in
`.github/workflows/desktop-release.yml`, the owners of changed behavior and
the relevant desktop GUI owners. Run GUI owners in fresh processes. Use
synthetic PDF/DOCX inputs and private settings/data directories. A native crash
or a memory-guard interruption is a failed qualification, even when other tests
or frozen smoke checks pass. Record skipped tests and unavailable native hosts.
On Windows, the GUI smoke removes its private browser-capture queue, so each
SQLite transaction connection must close at context exit to keep that cleanup
from leaving `queue.sqlite3` locked.

When a GUI owner exceeds a local process memory cap, retain the cap notification
and process identity before classifying a native abort. Collect the complete
test-node list once and run batches of at most 40 cases in fresh processes under
the same limits. Keep a manifest proving that every collected case was executed
exactly once; batching must not omit failing cases or replace behavioral checks.

From the clean build checkout:

```sh
python packaging/build_desktop.py
python packaging/smoke_desktop.py
python packaging/archive_desktop.py linux-x64
```

Use `windows-x64`, `macos-x64` or `macos-arm64` instead of `linux-x64` for the
corresponding native build. On macOS the last command creates a disk image
(`.dmg`) whose window shows Callimachus, an arrow and the Applications folder. Its
background and Finder layout are in `packaging/macos/disk-image`. The layout
stores the volume name `Callimachus`, the item names and the background path, so
changing any of them means saving the layout again with Finder. The smoke suite must pass all seven checks: Qt startup,
packaged self-test including Library PDF/DOCX import/review/save/reopen, CLI help,
OCR help, an answer from the Chrome native messaging host, synthetic PDF parse, and image-only PDF OCR. Preserve the fail-closed
license/source-inventory checks.

`build_desktop.py` also builds a separate console-mode `CallimachusBrowserHost`
from `packaging/browser_native_host.py`. Chrome native messaging requires the
host to use standard input and output, so it must stay separate from the
windowed desktop executable. The build places it beside the desktop executable
(`Contents/MacOS` in the macOS bundle), where both use the same libraries. The
build stops if the host needs a file the desktop does not ship. In source mode, the desktop creates a platform launcher for the same
entry point.

The desktop's **Install extension** action writes the Chrome native-host manifest
and registers it under the current user's Chrome Native Messaging registry key
on Windows. macOS and Linux use Chrome's Native Messaging Hosts directory. It
then requests installation of the Chrome Web Store extension and opens its
listing, where the operator can choose **Add to Chrome**. A packaged build
accepts only the Web Store extension; a source checkout also accepts the
unpacked extension in `extensions/callimachus`.

The existing `--package-self-test` also exercises historical HTML export with
synthetic sealed reports and absent or corrupt run databases. It checks History
discovery, SHA checksum versus authenticated HMAC labels, preserved decisions,
redaction and manifest integrity, and rejection of tampered or unauthenticatable
reports on the strict path. Its synthetic report uses the current human-report
projection schema (version 2); the production redaction gate remains strict.
The same probe also calls the human Desktop adapter
without a signing key, checking its unverified-signature notice and manifest while
preserving redaction and decisions. This permission is confined to historical
artifact-only export; live run and default CLI integrity gates remain strict.
Signing-key substitution is confined to these temporary fixtures; the
probe must not read real signing keys. The frozen smoke runner requires the
explicit historical-export success marker as well as the Library marker. Source
test success alone, or an older binary lacking this probe, does not qualify the
compiled historical-export path. No public `report-export --historical` option
is introduced for testing.

The same internal self-test constructs a disposable offscreen desktop and exercises
compact navigation, Settings search and synthetic saving, a temporary theme
preference, the cancelled settings-transfer dialog, and the return to a wide
layout. It also embeds a synthetic assisted-Fetch view, switches its detail tabs,
and restores Analysis while checking that moved layout items are invalidated
and the shared phase rail remains alive. This initializes `core/gui/shell/`,
`core/gui/settings/` and the assisted-Fetch view, including lazy imports. All data callbacks are synthetic and every QSettings access is
redirected to a temporary INI with fallbacks disabled; no user credentials or
external service is involved. Temporary state is removed on success and failure.
Only current validated GUI preferences are seeded into the probe settings. An
initialization or Qt callback exception fails the self-test. The smoke runner
also requires the `GUI shell/settings probe passed` marker, so an older executable
cannot qualify by returning zero without running the probe. The ordinary
`--qt-probe` remains lightweight; no new public CLI command is added.

Run the corresponding source regressions before freezing, then run the existing
smoke suite against each newly built native distribution. Source/offscreen test
success is not evidence that an earlier executable contains the reorganized
modules. Do not bypass a platform runtime/license gate merely to obtain this
qualification.

Every frozen smoke child process receives empty values for the secret settings
declared by `.env.example`, and the signing-key file override is removed. This
keeps inherited developer credentials out of package probes without changing
the build process environment or reading local `.env` values.

Linux's public `Callimachus` entry is a shell launcher which checks GNU glibc
before loading the internal `Callimachus.bin`. Its system helpers use the standard
`/usr/bin:/bin` search path when the caller has an empty `PATH`, without changing
the environment passed to the application. Ship both with the complete
`_internal` directory. Test the wrapper on the qualification baseline, including
arguments, paths with spaces and symlinked launch commands. Audit the final ELF
dependencies against the glibc 2.35 baseline; passing on a newer WSL distribution
alone is insufficient. Before distribution, also run:

```sh
python packaging/linux/collect_ubuntu_sources.py
```

For macOS, verify `LSMinimumSystemVersion=14.4`, every final Mach-O minimum and
architecture, and absence of absolute non-system library dependencies/RPATHs.
Run `codesign --verify --deep --strict` on the final `.app` after all changes.
An ad-hoc signature is not Developer ID signing or notarization, and checking
binary minimums on a newer Mac is not a test on macOS 14.4 itself.

### OpenSSL in source-built cryptography

The official Windows cryptography 51.0.1 wheel statically includes OpenSSL
4.1.1, which fixes the OpenSSL advisory of 1 December 2026. Source builds must
not ship an older, affected branch. The Intel macOS build in
`packaging/macos/prepare_cryptography.py` uses OpenSSL 3.5.10
(SHA-256 `809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03`).
The Store recipe replaces its historical OpenSSL 4.0.2 archive with the
`openssl_native_source` override in `security-source-inputs.json`, OpenSSL
4.1.1 (SHA-256 `cb6a1080edd2f71fd0cf785d57df479fe67998aa166151f407cb50e50db8fc62`).
That static build serves cryptography. CPython 3.13.15 does not link against
OpenSSL 4: its `_ssl` uses `SSLv3_method`, `TLSv1_method`, `TLSv1_1_method` and
`TLSv1_2_method`, which OpenSSL 4 removed. The Store CPython therefore links a
second static build, OpenSSL 3.5.10 from the same pin as the Intel macOS build
(`openssl_cpython_source` in `security-source-inputs.json`).
Both hashes match those published by OpenSSL and were recomputed on download.

### Qt 6.12 Store-native build

The retained official Qt 6.12 binaries report linker 14.44, while the selected
Microsoft-signed VCLibs framework (`14.0.33728.0`) contains runtime DLLs
`14.40.33728.0`. The project chooses a 14.39 toolset ceiling for that runtime;
this is a compatibility policy, not a Store requirement to compile Qt from
source. Microsoft's [runtime compatibility rule](https://learn.microsoft.com/en-us/cpp/porting/binary-compat-2015-2017)
requires a runtime at least as recent as the newest component toolset. The
source-build route is recorded in
`packaging/store/native-recipes/build-qt612-msvc1439.py` and
`qt612-source-inputs.json`. Qualify its build, PE audit, frozen smokes and fresh
Windows Sandbox installation; Store certification and the actual Windows 10
1809 baseline remain separate checks. The recipe requires explicit
paths to the verified Qt 6.12, PySide/Shiboken 6.12 and separate Qt PDF source
6.140, the exact MSVC 14.39 toolchain, SDK, Python 3.13.15, CMake, Ninja,
Perl and libclang. Run each named stage under the existing Windows RAM and
owned-process guard; the recipe itself is not a guard. Configure and build Qt,
install to a private prefix, then configure/build/install Qt PDF with full
WebEngine disabled, followed by the matching PySide build. Two build jobs are
used. Verify PDF and PDF Widgets, the PDF image plugin, wheel metadata and ABI,
and the final frozen imports before packaging. The Windows target macros are
not proof of Windows 10 1809 compatibility; test that baseline separately.
Do not mix old Qt wheels or unverified binaries into the new prefix.
`rebuild-native.ps1` runs these stages for its Qt and PySide steps, adds a
`wheel-pyside` stage that packages the verified build, and installs the
resulting PySide6 and shiboken6 6.12.1 wheels. They include Qt PDF, so the
Store inventory has no separate Essentials, Addons, Pdf or WebEngine wheels.

The source-built CPython must expose its matching Windows `pyconfig.h` in the
public include directory before configuring Shiboken. For a GIL-enabled Windows
build, verify the CPython build procedure and source hash before staging its
matching generated header; never substitute headers from another interpreter.
For a monolithic PySide subset, the recipe contains a hash-verified
Windows packaging correction for a missing Designer plugin only when Designer
is explicitly excluded from the requested subset. It does not fabricate the
plugin or waive checks for required bindings, Qt DLLs, PDF plugins, or wheel
metadata. `--no-qt-tools` limits tool executables separately. Reuse existing
Shiboken/PySide build outputs only after verifying their cache, compiler, Python,
Qt prefix and selected modules; qualify every resulting application package separately.

Invoke the recipe once per stage, under the external guard, in this order:
`configure-qt`, `build-qt`, `install-qt`, `configure-pdf`, `build-pdf`,
`install-pdf`, `build-pyside`. Each invocation requires `--vs`, `--sdk`,
`--cmake`, `--ninja`, `--python`, `--perl`, `--clang`, `--qt`, `--pdf`,
`--pyside`, `--build` and `--prefix` paths. Use short, private source/build
paths, preserve source checksums and stage logs, and stop if a configure
summary disables a required module. For this subset, produce the upstream
monolithic `PySide6==6.12.1` and `shiboken6==6.12.1` wheels with
`setup.py bdist_wheel --reuse-build`, retaining the verified build flags,
module subset and explicit tool/prefix paths. Inspect the actual compatible
wheel tags, metadata and Qt DLL hashes before installation. PDF/PDF Widgets
must be present as real bindings; the optional official split-wheel constraint
`PySide6_Pdf==6.12.1.140` does not require inventing split metadata for the
monolithic wheel. Do not install the generator into the application runtime or
emit empty Essentials/Addons/WebEngine distributions. The development tool
copy can be disabled with `--no-qt-tools`; required runtime plugins remain
subject to the normal presence and hash checks.

The Windows PDF build also requires the recipe's hash-verified patch to the
extracted `qwe_setup_toolchain.py`. Upstream's script otherwise reloads the
host SDK even when GN has a different `windows_sdk_path`. The patch accepts
only the recorded original or patched source hash, retains the real Visual
Studio installation, and pins the generated x64 environment to the selected
SDK and MSVC 14.39. Propagate `QWE_PINNED_SDK` to every configure/build child;
missing or mismatched SDK input must stop the build. Validate the generated
`environment.x64` before reusing it and after a successful build. Preserve the
original archive and patch hashes in release evidence. After an SDK mismatch,
use a fresh PDF build directory rather than reusing its object files.

Set `NINJAFLAGS=-j2` before configuring Qt PDF: its nested Ninja command does
not inherit CMake's job limit automatically. Keep the external RAM/process
guard. Do not change Visual Studio installation ACLs or register a system SDK
just to make the private build inputs visible.

### Windows installer and MSIX

With NSIS **3.10** on `PATH`, generate and test the standalone installer:

```sh
python packaging/windows/build_installer.py
python packaging/windows/smoke_installer.py
```

Its OS gate must reject unsupported Windows before staging the VC-runtime
preflight or installing application files. The standalone application also
checks its OS before loading settings, credentials or Qt. Microsoft Store/MSIX
processes do **not** execute that additional OS-version check; their existing
manifest minimum is enforced by Windows.

Create the MSIX with the reserved Store identity, publisher/display name, the
qualified x64 Microsoft VCLibs APPX and MakeAppx/MakePri from the selected Windows SDK:

```sh
python packaging/windows/build_msix.py --identity-name "$IDENTITY_NAME" --publisher "$PUBLISHER" --publisher-display-name "$PUBLISHER_DISPLAY_NAME" --version 3.0.0.0 --framework-appx "$VCLIBS_APPX" --makeappx "$MAKEAPPX"
```

The builder selects MakePri beside MakeAppx, then on PATH; use `--makepri` to
select it explicitly. It preserves the original N1 artwork and generates exact
pixel-size taskbar variants for default, light and dark shell surfaces. A
transparent manifest background alone does not suppress Windows' icon plate.
MakePri indexes only staged visual assets, retaining their `Assets/` paths and
the actual package identity. All variants stay in one `resources.pri`; a detailed
index check must find every expected taskbar candidate before MakeAppx runs.
A missing tool, empty index or missing candidate stops packaging without replacing
the previous artifact. Inspect the icon after a fresh installation in both shell
themes; PNG alpha checks alone do not qualify Windows' final rendering.

Do not invent a publisher or use a different CRT to make packaging pass. Keep
local test signing separate from Store submission. Hash and inspect each final
archive/MSIX, its source revision/dirty metadata, notices and source inventory
before replacing the previous VM copy. Replace the application only after those
checks pass; keep settings, credentials, runs and test papers separate from the
application directory. Store the receipts beside the new artifact, not over an
older build's evidence.


### Local CLI discovery qualification

Run `tests/test_local_executables.py` with the catalog and backend regressions
when changing local command lookup. Check a minimal desktop `PATH`, standard
installer locations, and identical executable selection for catalog checks and
verification on Windows, macOS and Linux. Windows npm launchers must preserve
argument boundaries without an arbitrary command shell; Unix fallback locations
must reject executables or directories writable by other users or groups.
Explicit user PATH entries remain the user's chosen installation locations.

Presence, authentication and service reachability are separate results. In
particular, an Ollama executable is not required for an already running Ollama
HTTP service. Real-account authentication/catalog probes require explicit user
scope and must not run generation tasks or record tokens. Normal package smoke
tests remain isolated from personal credentials.

FreeToken Desktop on Windows installs its managed engine at
`%LOCALAPPDATA%/FreeToken/venv/Scripts/ft.exe`; it need not be on PATH. Probe that
exact installer location rather than recursively searching application folders
or invoking PowerShell's unrelated `ft` alias. The native FreeToken engine is
not yet supported on macOS; its Jury entry remains visible but disabled there.

For authorized real service checks, retain the small test model's origin,
revision and SHA-256 and exercise Ollama's `/api/tags` and FreeToken's
`/v1/models` through the application's catalog checker. Record service absent,
empty catalog and populated catalog separately, plus missing/wrong-key refusal
when testing authentication. A catalog check is not an inference-quality test.
Stop only the temporary server processes owned by the test; leave personal
settings, credentials and existing services untouched.

### Replacing VM application copies and archives

Replace both the application and its archive at every known test-package
location. Updating a `.app` while leaving an older TAR beside it allows the old
application to be restored accidentally. Match each copied archive's SHA-256 to
the qualified artifact and inspect the embedded build revision before handing
it to the tester; the shared display version `3.0.0` does not distinguish builds.
Keep the deployment receipt with the new qualification evidence and preserve
settings, credentials, runs and test papers outside application replacement.
