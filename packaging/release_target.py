# packaging/release_target.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Decide what a desktop workflow run may publish and how its packages are marked.

The GitHub packages offer update checks only when they embed the GITHUB-RELEASE
marker. This module is the single owner of the rule that enables it, of the rule
that allows publication, and of the check that a package carries what was chosen.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_REPOSITORY = "SNatangelo/Callimachus"
MARKER_NAME = "GITHUB-RELEASE"
MARKER_VARIABLE = "CALLIMACHUS_GITHUB_RELEASE"
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}\Z")


def release_plan(
    *, version: str, repository: str, ref: str, event: str, publish_requested: bool,
) -> dict[str, str]:
    """Return the workflow outputs for this run, or stop on an inconsistent request."""
    version = version.strip()
    if _VERSION.match(version) is None:
        raise SystemExit(f"VERSION is not a stable numeric version: {version!r}")
    tag = f"v{version}"
    tag_ref = f"refs/tags/{tag}"
    branch_ref = f"refs/heads/Callimachus-{version}"
    if ref.startswith("refs/tags/") and ref != tag_ref:
        raise SystemExit(f"{ref} does not match VERSION ({tag})")
    public = repository == PUBLIC_REPOSITORY
    release_ref = ref in (tag_ref, branch_ref)
    if publish_requested and not (public and release_ref):
        raise SystemExit(
            f"publication requires {PUBLIC_REPOSITORY} at {branch_ref} or {tag_ref}, "
            f"not {repository} at {ref}"
        )
    # A pushed tag is itself the request to publish. A manual run must ask for it.
    publish = public and (
        (event == "push" and ref == tag_ref)
        or (event == "workflow_dispatch" and publish_requested)
    )
    return {
        "release_tag": tag,
        "source_version": version,
        # The marker follows the source, not the publish choice: packages built
        # from a release ref may also be attached to the release by hand.
        "github_release": "1" if public and release_ref else "0",
        "publish": "true" if publish else "false",
    }


def packaged_resources(executable: Path, platform: str) -> Path:
    """Return the folder the frozen application reads its resources from."""
    if platform == "darwin":
        return executable.parents[1] / "Frameworks"
    return executable.parent / "_internal"


def check_release_marker(resources: Path, environment: Mapping[str, str]) -> None:
    """Stop when a package's update-check marker differs from the selected mode."""
    expected = environment.get(MARKER_VARIABLE) == "1"
    present = (resources / MARKER_NAME).is_file()
    if expected and not present:
        raise SystemExit(
            f"GitHub release package lacks {MARKER_NAME}: it would never offer updates"
        )
    if present and not expected:
        raise SystemExit(f"package carries {MARKER_NAME} but is not a GitHub release build")
    print(f"GitHub update checks in this package: {'enabled' if present else 'disabled'}")


def _github_json(repository: str, token: str) -> Callable[[str], dict | None]:
    def get(path: str) -> dict | None:
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repository}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "User-Agent": "Callimachus-release-gate",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise SystemExit(
                f"GitHub API returned HTTP {error.code} while validating the release target"
            ) from error
    return get


def existing_tag(get: Callable[[str], dict | None], tag: str, commit: str) -> bool:
    """Return whether the tag exists on this commit; refuse any other state."""
    encoded = urllib.parse.quote(tag, safe="")
    reference = get(f"git/ref/tags/{encoded}")
    if reference is not None:
        target = reference.get("object", {})
        for _ in range(8):
            if target.get("type") == "commit":
                break
            if target.get("type") != "tag":
                raise SystemExit(f"unexpected release tag target type: {target.get('type')!r}")
            annotated = get(f"git/tags/{target.get('sha', '')}")
            if annotated is None:
                raise SystemExit("could not resolve the existing annotated release tag")
            target = annotated.get("object", {})
        else:
            raise SystemExit("release tag nesting is too deep to verify safely")
        if target.get("sha") != commit:
            raise SystemExit("the release tag points to a different commit; refusing publication")
    if get(f"releases/tags/{encoded}") is not None:
        raise SystemExit("a release already exists for this tag; refusing to overwrite it")
    return reference is not None


def _write_outputs(values: Mapping[str, str]) -> None:
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8", newline="\n") as output:
        for name, value in values.items():
            output.write(f"{name}={value}\n")
            print(f"{name}={value}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("plan", "check-tag"))
    command = parser.parse_args().command
    if command == "plan":
        _write_outputs(release_plan(
            version=(ROOT / "VERSION").read_text(encoding="utf-8"),
            repository=os.environ["GITHUB_REPOSITORY"],
            ref=os.environ["GITHUB_REF"],
            event=os.environ["GITHUB_EVENT_NAME"],
            publish_requested=os.environ.get("PUBLISH_RELEASE") == "true",
        ))
        return
    get = _github_json(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    exists = existing_tag(get, os.environ["RELEASE_TAG"], os.environ["RELEASE_COMMIT"])
    _write_outputs({"tag_exists": "true" if exists else "false"})


if __name__ == "__main__":
    main()
