# Release channels: who builds what

Callimachus has two distribution channels. They share the application source and
differ in who builds them and in how the installed app is updated.

| | GitHub desktop packages | Microsoft Store package |
|---|---|---|
| Built by | GitHub Actions, in `SNatangelo/Callimachus` | The maintainer, locally on Windows |
| Output | Windows installer and ZIP, Linux archive, macOS disk images (Apple Silicon and Intel) | `Callimachus.msix` (Windows x64) |
| Recipe | `.github/workflows/desktop-release.yml`, which runs `packaging/build_desktop.py` | `packaging/store/native-recipes/freeze-store-native.py`, then `packaging/windows/build_msix.py` |
| Published by | The workflow's `release` job | The maintainer, in Partner Center |
| Updates | The app checks once at startup and in **About**, and links to the release page | Microsoft Store updates the app; **About** has no update button |

Do not build the published GitHub packages on a local computer, and do not expect
a local Store freeze to show the update button.

## GitHub desktop packages

An installed app offers update checks only when its package embeds the file
`GITHUB-RELEASE` and the process has no Microsoft Store package identity.
In the workflow, `packaging/release_target.py` alone decides when the file is
added: the repository is `SNatangelo/Callimachus` and the source is either the
tag `v<VERSION>` or the branch `Callimachus-<VERSION>`, with `<VERSION>` read
from the `VERSION` file. The same rule covers packages that are built by hand
from the release branch and attached to a release later.

The package check (`packaging/smoke_desktop.py`) and, on Windows, the installer
check (`packaging/windows/smoke_installer.py`) stop the run when the file is
missing from a release package or present in any other package. Publication needs
every platform to pass, so a release without update checks cannot be published
by the workflow.

The workflow also builds, without publishing, the platforms affected by a pull
request to `main`.

To publish:

1. Set `VERSION`. Optionally add `docs/releases/<VERSION>.md`; it becomes the
   text of the release. Without it GitHub generates the notes.
2. Either push the tag `v<VERSION>`, or start **Desktop packages** by hand on the
   branch `Callimachus-<VERSION>` (or on the tag) with **publish_release** on.
   A manual run without that option builds the packages and publishes nothing.
   The workflow refuses a tag that points to another commit and a release that
   already exists.
3. When the release is public, set the version in
   `https://callimachus.science/app/v1/latest.json`, for example
   `{"version":"3.0.0"}`. Installed apps compare themselves with that file only;
   until it changes they do not announce the new version. The workflow does not
   update it.

## Microsoft Store package

Follow [the Store build](../../deployment/microsoft-store-build.md)
and the [Store contract](../../deployment/microsoft-store.md), from a clean
checkout of the release commit:

1. Prepare the pinned inputs and the native runtime as described there.
2. Freeze with `packaging/store/native-recipes/freeze-store-native.py`. Leave
   `CALLIMACHUS_GITHUB_RELEASE` unset: the Store package must not embed
   `GITHUB-RELEASE`.
3. Run the frozen checks with `validate-frozen-runtime.py`, as that page
   describes. All of them must pass.
4. Build the package with `packaging/windows/build_msix.py`, which refuses a
   distribution that embeds `GITHUB-RELEASE`. Then upload it to
   Partner Center.

A local freeze made with this recipe can also be used to try the app before a
release. It has the Store behaviour, without the update button.
