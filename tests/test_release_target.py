# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which workflow runs publish, and which packages offer GitHub update checks."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from core.app import release_updates


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = "SNatangelo/Callimachus"
OTHER = "example/another-repository"
TAG = "refs/tags/v3.0.0"
BRANCH = "refs/heads/Callimachus-3.0.0"


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / "packaging" / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def target():
    return _load("release_target_under_test", "release_target.py")


def _plan(target, repository, ref, event="workflow_dispatch", publish=False, version="3.0.0\n"):
    return target.release_plan(
        version=version, repository=repository, ref=ref, event=event,
        publish_requested=publish,
    )


@pytest.mark.parametrize(
    ("repository", "ref", "event", "requested", "marker", "publish"),
    [
        (PUBLIC, TAG, "push", False, "1", "true"),
        (PUBLIC, BRANCH, "workflow_dispatch", True, "1", "true"),
        (PUBLIC, TAG, "workflow_dispatch", True, "1", "true"),
        # Packages built by hand from a release ref can be attached to a release.
        (PUBLIC, BRANCH, "workflow_dispatch", False, "1", "false"),
        (PUBLIC, TAG, "workflow_dispatch", False, "1", "false"),
        (PUBLIC, "refs/heads/main", "workflow_dispatch", False, "0", "false"),
        (PUBLIC, "refs/heads/Callimachus-2.0.2", "workflow_dispatch", False, "0", "false"),
        (PUBLIC, "refs/pull/7/merge", "pull_request", False, "0", "false"),
        (OTHER, TAG, "push", False, "0", "false"),
        (OTHER, TAG, "workflow_dispatch", False, "0", "false"),
        (OTHER, BRANCH, "workflow_dispatch", False, "0", "false"),
    ],
)
def test_release_plan_marks_and_publishes_only_public_release_refs(
    target, repository, ref, event, requested, marker, publish,
):
    assert _plan(target, repository, ref, event, requested) == {
        "release_tag": "v3.0.0", "source_version": "3.0.0",
        "github_release": marker, "publish": publish,
    }


@pytest.mark.parametrize(
    ("repository", "ref"),
    [
        (PUBLIC, "refs/heads/main"),
        (PUBLIC, "refs/heads/Callimachus-2.0.2"),
        (OTHER, BRANCH),
        (OTHER, TAG),
    ],
)
def test_publication_is_refused_anywhere_else(target, repository, ref):
    with pytest.raises(SystemExit, match="publication requires"):
        _plan(target, repository, ref, publish=True)


@pytest.mark.parametrize("repository", [PUBLIC, OTHER])
def test_tag_must_match_version(target, repository):
    with pytest.raises(SystemExit, match="does not match VERSION"):
        _plan(target, repository, "refs/tags/v2.0.2", "push")


@pytest.mark.parametrize("version", ["", "3.0", "3.0.0rc1", "v3.0.0", "3.0.0\nx=1", "03.0.0"])
def test_unstable_version_is_refused(target, version):
    with pytest.raises(SystemExit, match="VERSION"):
        _plan(target, PUBLIC, TAG, version=version)


def test_plan_command_writes_the_workflow_outputs(target, monkeypatch, tmp_path):
    output = tmp_path / "output"
    (tmp_path / "VERSION").write_text("3.0.0\n", encoding="utf-8")
    monkeypatch.setattr(target, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["release_target.py", "plan"])
    for name, value in {
        "GITHUB_REPOSITORY": PUBLIC, "GITHUB_REF": BRANCH, "PUBLISH_RELEASE": "true",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_OUTPUT": str(output),
    }.items():
        monkeypatch.setenv(name, value)
    target.main()
    assert output.read_text(encoding="utf-8").splitlines() == [
        "release_tag=v3.0.0", "source_version=3.0.0", "github_release=1", "publish=true",
    ]


def test_package_marker_must_match_the_selected_mode(target, tmp_path):
    selected = {"CALLIMACHUS_GITHUB_RELEASE": "1"}
    with pytest.raises(SystemExit, match="never offer updates"):
        target.check_release_marker(tmp_path, selected)
    target.check_release_marker(tmp_path, {})
    (tmp_path / "GITHUB-RELEASE").touch()
    target.check_release_marker(tmp_path, selected)
    for environment in ({}, {"CALLIMACHUS_GITHUB_RELEASE": "0"}):
        with pytest.raises(SystemExit, match="not a GitHub release build"):
            target.check_release_marker(tmp_path, environment)


def test_checked_marker_is_the_one_the_application_reads(target, monkeypatch, tmp_path):
    executable = tmp_path / "Callimachus" / "Callimachus.exe"
    resources = target.packaged_resources(executable, "win32")
    assert resources == tmp_path / "Callimachus" / "_internal"
    bundle = tmp_path / "Callimachus.app" / "Contents"
    assert target.packaged_resources(
        bundle / "MacOS" / "Callimachus", "darwin",
    ) == bundle / "Frameworks"

    resources.mkdir(parents=True)
    monkeypatch.setattr(release_updates.sys, "frozen", True, raising=False)
    monkeypatch.setattr(release_updates.sys, "platform", "linux")
    assert not release_updates.is_github_distribution(resources)
    (resources / target.MARKER_NAME).touch()
    assert release_updates.is_github_distribution(resources)


def test_frozen_smoke_stops_before_launch_when_the_marker_is_missing(monkeypatch, tmp_path):
    smoke = _load("release_marker_smoke", "smoke_desktop.py")
    executable = tmp_path / "Callimachus"
    executable.write_bytes(b"executable")
    monkeypatch.setattr(smoke, "executable_path", lambda: executable)
    monkeypatch.setattr(smoke, "verify_windows_gui_binary", lambda _path: None)
    monkeypatch.setattr(smoke, "check_linux_graphics_bundle", lambda: None)
    monkeypatch.setattr(smoke, "check_macos_minimum_version", lambda: None)
    monkeypatch.setattr(
        smoke.subprocess, "run",
        lambda *_args, **_kwargs: pytest.fail("launched before the marker check"),
    )
    monkeypatch.setenv("CALLIMACHUS_GITHUB_RELEASE", "1")
    with pytest.raises(SystemExit, match="lacks GITHUB-RELEASE"):
        smoke.main()


def test_installed_smoke_stops_when_the_marker_is_missing(monkeypatch, tmp_path):
    smoke = _load("release_marker_installer_smoke", "windows/smoke_installer.py")
    setup = tmp_path / "Callimachus-Setup.exe"
    setup.write_bytes(b"synthetic installer")
    install_root = tmp_path / "install"
    monkeypatch.setattr(smoke, "SETUP", setup)
    monkeypatch.setattr(smoke, "BUILD_ROOT", tmp_path)
    monkeypatch.setattr(smoke, "INSTALL_ROOT", install_root)
    monkeypatch.setattr(smoke, "verify_windows_gui_binary", lambda _path: None)
    monkeypatch.setattr(smoke.sys, "platform", "win32")
    monkeypatch.setenv("CALLIMACHUS_GITHUB_RELEASE", "1")
    launched = []

    def run(argv, **_kwargs):
        launched.append(argv[0])
        (install_root / "Callimachus").mkdir(parents=True)
        (install_root / "Callimachus" / "Callimachus.exe").write_bytes(b"executable")
        return smoke.subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(smoke.subprocess, "run", run)
    with pytest.raises(SystemExit, match="lacks GITHUB-RELEASE"):
        smoke.main()
    assert launched == [str(setup)]


def _api(responses):
    return lambda path: responses.get(path)


COMMIT = {"object": {"type": "commit", "sha": "abc"}}


def test_new_and_matching_tags_are_accepted(target):
    assert target.existing_tag(_api({}), "v3.0.0", "abc") is False
    assert target.existing_tag(_api({"git/ref/tags/v3.0.0": COMMIT}), "v3.0.0", "abc") is True
    annotated = {"object": {"type": "tag", "sha": "note"}}
    assert target.existing_tag(
        _api({"git/ref/tags/v3.0.0": annotated, "git/tags/note": COMMIT}), "v3.0.0", "abc",
    ) is True


@pytest.mark.parametrize(
    ("responses", "message"),
    [
        ({"git/ref/tags/v3.0.0": {"object": {"type": "commit", "sha": "other"}}}, "different commit"),
        ({"git/ref/tags/v3.0.0": COMMIT, "releases/tags/v3.0.0": {"id": 1}}, "already exists"),
        ({"releases/tags/v3.0.0": {"id": 1}}, "already exists"),
        ({"git/ref/tags/v3.0.0": {"object": {"type": "tree", "sha": "abc"}}}, "unexpected"),
        ({"git/ref/tags/v3.0.0": {"object": {"type": "tag", "sha": "gone"}}}, "could not resolve"),
        ({"git/ref/tags/v3.0.0": {"object": {"type": "tag", "sha": "loop"}},
          "git/tags/loop": {"object": {"type": "tag", "sha": "loop"}}}, "too deep"),
    ],
)
def test_moved_tags_and_existing_releases_are_refused(target, responses, message):
    with pytest.raises(SystemExit, match=message):
        target.existing_tag(_api(responses), "v3.0.0", "abc")
