# Microsoft Store build — Callimachus 3.0

The Store package uses the same application sources as the standalone releases,
but a separately qualified native runtime. Keep local installation signing
separate from the unsigned upload submitted to Microsoft.

## Selected runtime and package identity

The selected framework is `Microsoft.VCLibs.140.00.UWPDesktop` x64, package
`14.0.33728.0`, whose DLLs are `14.40.33728.0`. The matching native toolset
ceiling is MSVC 14.39. This is the project's runtime compatibility choice;
Microsoft Store does not generally require rebuilding Qt. Official newer-toolset
binaries require a sufficiently new runtime and must not be substituted without
requalification.

| Field | Value |
|---|---|
| Python | CPython 3.13.15, rebuilt for Windows x64 |
| Compiler | MSVC 19.39.33523.0; toolset directory 14.39.33519 |
| Linker | 14.39.33523.0 |
| SDK packages | Microsoft.Windows.SDK.CPP / CPP.x64 10.0.26100.9169 |
| SDK headers/libraries/tool version | 10.0.26100.0 |
| Package name | `StefanoNatangelo.Callimachus` |
| Publisher | `CN=C9B83C55-1183-42F2-BE26-199806402671` |
| Publisher display name | `Stefano Natangelo` |
| Architecture | x64 |
| Application version | 3.0.0 |
| Minimum Windows | 10.0.17763.0 |

Selected framework Appx SHA256:
`077a3d1a5d0622bd3004dca85f5e192d6e98ec79b83d4aa06766759ea6c09c3d`.
The name, publisher and display name must match Partner Center.

Compiler, framework package, and framework DLL versions use different version
spaces. The directory name `vclibs-desktop-14.51` does **not** identify the
selected framework version; inspect its manifest, DLL versions, and hash. Do not
replace a framework with a different download just because both files are named
`Microsoft.VCLibs.x64.14.00.Desktop.appx`.

## Recipes and source inputs

- [`packaging/store/`](../../packaging/store/): input recovery, native build recipes,
  dependency versions, source provenance and runtime hash inventory. Its
  [README](../../packaging/store/README.md) says which records are historical and
  which describe the current runtime.
- [`packaging/build_desktop.py`](../../packaging/build_desktop.py): application
  freeze and third-party notice assembly.
- [`packaging/windows/build_msix.py`](../../packaging/windows/build_msix.py): MSIX assembly,
  selected-framework validation, manifest and Store assets.
- [`packaging/smoke_desktop.py`](../../packaging/smoke_desktop.py): frozen runtime
  checks, including actual OCR.
- [`source-inputs.json`](../../packaging/store/source-inputs.json): source
  archive URLs and hashes on the public
  [v1.1.0 release](https://github.com/SNatangelo/Callimachus/releases/tag/v1.1.0),
  used as historical dependency inputs.
- `security-source-inputs.json`, `release-alignment-inputs.json` and
  `qt612-source-inputs.json` in `packaging/store/native-recipes/`: the sources
  that replace the historical ones in the current runtime.

Acquire Microsoft's licensed SDK, compiler, framework and build tools separately.
They are not stored in Git. Neither signing keys nor provider credentials belong
in the build instructions, source archives, package or repository.

## Runtime and source preparation

Use a clean Windows x64 checkout. Follow
[Desktop packaging](../maintainers/packaging/desktop-build.md), including its
[Qt 6.12 Store-native build](../maintainers/packaging/desktop-build.md#qt-612-store-native-build)
stages. Prepare inputs in the build directory before running the native recipes;
executing them directly from `packaging/store/` is incorrect. `prepare_sources.py`
recovers the pinned inputs and copies the recipes into that directory. An
installed Git and a build-host Python are normal prerequisites; no saved
Callimachus build directory is a prerequisite.

From the checkout root, inspect or recover the source inputs:

```powershell
python packaging/store/prepare_sources.py --list
if ($LASTEXITCODE -ne 0) { throw 'Source input plan failed' }
python packaging/store/prepare_sources.py
if ($LASTEXITCODE -ne 0) { throw 'Source recovery failed' }
```

Use Python 3.13 or newer for this preparation helper. It validates SHA256 before
extraction, refuses to overwrite extracted source trees, and does not compile.
The original OmegaConf and MuPDF wheels in its plan are public upstream inputs.

Recover tools with `python packaging/store/prepare_tools.py`, then follow
[the compiler installation and version gates](microsoft-store-tools.md).
That document lists every prepared tool path and the exact Microsoft component.
Neither tool preparation nor source preparation compiles Callimachus.

After preparation, inspect the native build plan:

```powershell
$NativeRoot = Join-Path (Get-Location) 'build/desktop/native-14.40'
$ToolsRoot = Join-Path (Get-Location) 'build/store-tools'
$VsRoot = Join-Path $ToolsRoot 'vs-build-tools'
$BootstrapPython = Join-Path $ToolsRoot 'python-3.13.15/tools/python.exe'
& "$NativeRoot/rebuild-native.ps1" -ToolsRoot $ToolsRoot -VsRoot $VsRoot `
  -BootstrapPython $BootstrapPython
if (-not $?) { throw 'Native build plan failed' }
```

To execute that same plan, add `-Build`. The stages run in dependency order:
Bootstrap, OpenSSL, OpenSSLCPython, CPython, Qt, PySide, NativeWheels, Lingua,
MuPDF, ONNXRuntime, PyInstaller, FinalInventory. `-Stage` can select a stage for a
deliberate retry; its prerequisites must already be prepared. This creates the
final Python environment and 17 native wheels. `-QualifiedSecurityWheels <cache>` reuses the Brotli 1.2.1 and Pillow
13.0.0 wheels qualified earlier instead of rebuilding Pillow's codec stack;
`qualified-security-wheels.json` pins their SHA-256 and size, and any mismatch
stops the build. The Lingua stage builds lingua-language-detector 2.2.0 with
maturin and Rust 1.88 from a fresh extraction of the verified lingua-rs v1.8.0
commit archive; only its `pyproject.toml` feature list is patched, and Cargo
verifies each crate against the pinned `Cargo.lock` (`--locked --offline`). The final environment is checked against all 51
package versions in `expected-store-inventory.json` and fails on any extra
distribution.
`bootstrap-distributions.json` and `bootstrap-requirements.txt` preserve the
separate build-tool environment, including the source-build backends.

Every pip install that `rebuild-native.ps1` itself runs and that can reach PyPI uses
`--only-binary=:all: --require-hashes` with a hash lock in `native-recipes/`, and a
distribution without a matching hash fails the install. The `pip wheel` source
builds run with `--no-index --no-deps --no-build-isolation` on local source trees.
The pip-audit tool venv that `dependency_audit.py` prepares when the script audits
a venv is not one of these installs, and these locks do not cover it. The locks:

- `bootstrap-lock.txt` holds the bootstrap venv's pins from `bootstrap-requirements.txt`.
  It is installed without `--no-deps`, so a missing dependency also fails.
- `store-build-tools-lock.txt` holds Cython, packaging, setuptools and wheel for the
  PySide build venv and for the bootstrap re-pins.
- `expected-store-pure-lock.txt` holds the final venv's pure pins from
  `expected-store-pure-requirements.txt`. It is installed with `--no-deps`, because
  their native dependencies are installed next, offline, from the locally built
  wheels; the expected inventory then rejects anything missing or extra.

Each lock's header holds the `uv pip compile` command that made it, for Windows
x64 and Python 3.13, from the `.in` file beside it. Regenerate the lock whenever its pin list changes, and
do not add an install that skips it.

The build uses this layout:

```text
<checkout>/
  build/store-tools/                  # recovered tools; installed VS Build Tools
  build/desktop/
    native-14.40/                     # source preparation copies recipes here
      Python-3.13.15/
      bootstrap/                     # Python build utilities
      final-venv/                    # application build environment
      python-sources/
      wheels/
      framework-runtime/
    tools/
      vclibs-desktop-14.51/           # selected Appx, MSI and cabinet for audit
```

`rebuild-native.ps1` and the activation/CPython helpers accept explicit tool paths.
Their default tool root is inside the checkout. The short `R:` mapping used by
the dependency helpers must point to this checkout's native directory.

Check an existing `R:` mapping before using it; never repoint another
checkout's drive.

Preserve hashes, patches, compiler/SDK versions and build options. Never
fabricate bindings or omit PDF, OCR, codecs or plugins merely to pass packaging.

### Native environment and package versions

`expected-store-inventory.json` and `expected-store-pure-requirements.txt` record
the current Store runtime, which tracks the desktop release constraints:
Qt/PySide 6.12.1, NumPy 2.5.5, OpenCV headless 5.0.0.93, PyMuPDF 1.28.2 and
ONNX Runtime 1.32.0, plus the security sources. Do not substitute current PyPI
wheels for the native builds: they can require a newer CRT than the selected
framework provides.

OpenSSL is linked statically and no OpenSSL DLL ships (`/p:SkipCopySSLDLL=true`).
CPython 3.13.15's `_ssl` still uses TLS version methods that OpenSSL 4 removed,
so the OpenSSLCPython stage builds OpenSSL 3.5.10 (the pin of the Intel macOS
cryptography build) for `_ssl` and `_hashlib`, while cryptography links OpenSSL
4.1.1. When the static libcrypto imports the Windows certificate store,
`cpython-build.ps1` adds `crypt32.lib` through the `LINK` environment variable
instead of editing CPython's props. The CPython and FinalInventory stages check
both versions and the absence of OpenSSL DLLs, and the notices carry the OpenSSL
licence of each version.

lingua-language-detector 2.2.0 has no PyPI source archive; its source is the
lingua-rs v1.8.0 tag (commit `77e94d1a2a8e49bed873a7c502bcb51ba803ef0f`), whose
`pyproject.toml` declares that distribution and version. `prepare_sources.py`
recovers the GitHub archive of that commit from the `lingua_source` row of
`release-alignment-inputs.json` (size and SHA-256 computed on download, commit in
the pax header, one root folder); `prepare_sources.py --only <filename>` recovers
that input alone. The lingua-py v2.2.0 tag holds no Rust code.

OmegaConf 2.0.6 has dependency metadata rejected by modern pip. Restore its
pinned wheel directly, without asking current pip to resolve the invalid
historical dependency specifier. The exact wheel URL and SHA256 are in
`packaging/store/original-wheel-inputs.json`.

The MuPDF binding recipe requires the compatible engine/development files,
supplied through `CALLIMACHUS_ORIGINAL_PYMUPDF`. It uses
`pymupdf-1.28.2-cp310-abi3-win_amd64.whl` from `release-alignment-inputs.json`,
with the MuPDF 1.28.2 source. The binding and `_extra` extension are rebuilt for
CPython 3.13; the original wheel is an engine input, not the final installed
PyMuPDF wheel.

### Reusing a verified native environment

For application-only changes, reuse a matching verified native environment.
Verify platform, architecture, Python ABI, Qt/PDF/PySide versions, compiler,
framework and component hashes before reuse. Rebuild the application, run its
source and frozen tests and audit the final PE imports for every release.
Native caches contain no credentials, settings or user documents and are not
release source archives.

## Freeze and assemble

Run from the checkout root, after preparing the final environment and framework:

```powershell
$NativeRoot = Join-Path (Get-Location) 'build/desktop/native-14.40'
$BuildPython = Join-Path $NativeRoot 'final-venv/Scripts/python.exe'
& $BuildPython "$NativeRoot/stage-framework-runtime.py"
if ($LASTEXITCODE -ne 0) { throw 'Framework staging failed' }
& $BuildPython "$NativeRoot/freeze-store-native.py" 2>&1 |
  Tee-Object "$NativeRoot/freeze-store-native-4.log"
if ($LASTEXITCODE -ne 0) { throw 'Application freeze failed' }
```

The freeze extends the external CRT set to the eight selected framework DLLs
and checks their actual bytes before excluding them from the payload.
Keep that driver: a generic application freeze alone is not the Store procedure.
The driver also selects `--windowed`. Its executable must have the Windows GUI
subsystem so Store activation does not allocate a terminal window. Validate
stdout and stderr capture through a real Qt `QProcess`, then run the frozen
PDF/OCR smoke checks before assembling the MSIX.
The standard fresh build output is `build/desktop/dist/`.

```powershell
$FrameworkAppx = Join-Path (Get-Location) 'build/desktop/tools/vclibs-desktop-14.51/Microsoft.VCLibs.x64.14.00.Desktop.appx'
$MakeAppx = Join-Path (Get-Location) 'build/store-tools/windows-sdk-headers-libs/Windows Kits/10/bin/10.0.26100.0/x64/makeappx.exe'
& $BuildPython packaging/windows/build_msix.py `
  --identity-name 'StefanoNatangelo.Callimachus' `
  --publisher 'CN=C9B83C55-1183-42F2-BE26-199806402671' `
  --publisher-display-name 'Stefano Natangelo' `
  --version '3.0.0.0' `
  --framework-appx $FrameworkAppx `
  --makeappx $MakeAppx
if ($LASTEXITCODE -ne 0) { throw 'MSIX assembly failed' }
Get-FileHash build/desktop/artifacts/Callimachus.msix -Algorithm SHA256
```

Choose the four-part package version appropriate to the Store submission;
updates must satisfy the Store's version ordering. MakePri must accompany
MakeAppx or be selected explicitly. The build verifies that the PRI contains
all required icon variants before replacing an artifact. Preserve the N1
artwork and inspect a fresh install in both Windows shell themes.

Microsoft signs Store submissions. Keep the upload MSIX unsigned; use a separate
signed test copy and a test certificate for local installation. Do not run the
NSIS builder or include its prerequisite installer in the MSIX.

## Qualification and submission

Audit every final PE dependency against the selected framework and retain its
Microsoft signature/hash evidence. The PE audit reads the captured
`freeze-store-native-4.log` and also checks the signature of the selected
Microsoft MSI. Generate fresh evidence for the actual MSI:

```powershell
$Msi = Join-Path (Get-Location) 'build/desktop/tools/vclibs-desktop-14.51/VC_CRT.Desktop.Appx.140.msi'
$Signature = Get-AuthenticodeSignature -LiteralPath $Msi
if ($Signature.Status -ne 'Valid' -or
    $Signature.SignerCertificate.Subject -notmatch 'Microsoft Corporation') {
  throw 'Selected framework MSI signature is not valid Microsoft evidence'
}
$AuditDir = Join-Path $NativeRoot 'final-pe-audit'
$SignatureProof = @{
  path = (Resolve-Path -LiteralPath $Msi).Path
  sha256 = (Get-FileHash -LiteralPath $Msi -Algorithm SHA256).Hash.ToLowerInvariant()
  status = [string]$Signature.Status
  signer = $Signature.SignerCertificate.Subject
} | ConvertTo-Json
[IO.File]::WriteAllText("$AuditDir/msi-signature.json", $SignatureProof,
  [Text.UTF8Encoding]::new($false))
& $BuildPython "$AuditDir/audit_final_pe.py"
if ($LASTEXITCODE -ne 0) { throw 'Native PE audit failed' }
$AuditReport = Get-Content "$AuditDir/report.json" -Raw | ConvertFrom-Json
if (-not $AuditReport.audit_pass) { throw 'Native PE audit reported violations' }
& $BuildPython "$NativeRoot/validate-frozen-runtime.py"
if ($LASTEXITCODE -ne 0) { throw 'Frozen runtime validation failed' }
```

Test a fresh standard-user installation with only the dependencies declared by
the package. Exercise launch, GUI navigation, synthetic credential storage,
PDF/OCR, task handling, reporting, redacted export and uninstall. Test the actual
supported Windows baseline; a run on a newer Windows version alone does not prove
Windows 10 1809 support.

Publish corresponding application and dependency sources and notices. Keep
build receipts tied to the exact source revision and final artifact hash.
Never publish credentials, signing private keys, personal runs or memory dumps.
Follow the [submission contract and test gates](microsoft-store.md).
A successful build or local installation is not Store certification.
