# Microsoft Store build records

See [the recorded build procedure](../../docs/deployment/microsoft-store-build.md).

`source-inputs.json` is the public v1.1.0 supplementary source publication
inventory. Its hashes identify the published archives, not a new release.
`native-recipes/` preserves the corresponding small build scripts and source /
dependency inventories. Copy them to `build/desktop/native-14.40` before use.

The source and distribution JSON files in `native-recipes/` are historical
receipts; keep their recorded versions unchanged. That includes
`python-sources/manifest.json`, `source-manifest.json`, the `retained-*` and
verification JSON files, `original-distributions.json` and
`final-pure-requirements-no-omega.txt`. The current Store runtime is described
separately by `expected-store-inventory.json` and
`expected-store-pure-requirements.txt`, which follow the desktop release
constraints (certifi 2026.11.20, pip 26.3.1, setuptools 84.2.1, wheel 0.48.0,
pypdfium2 5.15.2, rapidocr 3.10.1). `prepare-final-requirements.py` renders the
expected inventory with the security pins overlaid. The FinalInventory stage of
`rebuild-native.ps1` fails on any installed version that differs from the
expected inventory and those pins, and on any distribution outside it. Run
`python packaging/bootstrap_pip.py` before any pip network operation so the
pinned pip wheel is verified first.

`security-source-inputs.json` replaces the historical Brotli, Pillow,
cryptography 50.0.1 and OpenSSL 4.0.2 inputs with verified security sources
(cryptography 51.0.1, OpenSSL 4.1.1); the historical receipts stay unchanged.
`release-alignment-inputs.json` likewise replaces NumPy 2.5.3 with 2.5.5, OpenCV
(`opencv-python` becomes `opencv-python-headless` 5.0.0.93, which rapidocr 3.10.1
requires), PyMuPDF/MuPDF 1.28.0 and the original PyMuPDF engine wheel with the
1.28.2 inputs. `qt612-source-inputs.json` replaces the Qt/PySide 6.11.2 archives
with Qt 6.12.1, PySide 6.12.1 and the Qt PDF 6.140.1 source. ONNX Runtime is
built from the v1.32.0 tag commit. Its `lingua_source` row pins the GitHub archive
of lingua-rs commit 77e94d1a (v1.8.0) by size and SHA-256; `prepare_sources.py`
also checks the commit in its pax header and its single root, and the Lingua
stage extracts it fresh on every run instead of cloning. `prepare_sources.py` rejects any of these rows
that no longer match the active release constraint or its historical receipt.

`prepare_sources.py` recovers the hash-pinned public source archives and original
upstream wheel inputs and places them in the recipe layout. Its `--list` mode
prints the recovery plan without touching the build directory. It does not use
the optional retained artifacts under `output/` and does not compile programs.

`prepare_tools.py` recovers public Microsoft SDK/framework inputs and portable
build tools into `build/store-tools`. The linked guide records installation of
the exact Visual Studio component and compiler version checks. The native
driver prints its plan by default; only `-Build` executes compilation. It
preserves the historical `R:` short-path requirement and checks an existing
mapping before using it. The CPython script's MSVC directory is 14.39.33519;
the actual compiler/linker build is 14.39.33523. Framework DLLs are 14.40.33728.0.

The framework manifest in this repository corrects a publication receipt error:
`appx_sha256` binds the selected Microsoft framework Appx, not Callimachus.msix.
Its eight DLL hashes are retained unchanged.

Never copy development signing keys, provider credentials, run databases,
compiler installations, virtual environments, wheels or frozen distributions
into this directory. This directory records the build, not certification.
