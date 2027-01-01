"""The desktop release installs only hash-locked distributions (B15-01).

Offline checks: every entry of the release lock and of the pip-audit tool lock is
``==``-pinned with sha256 hashes, both agree with ``release-constraints.txt`` on
each release target, the release lock satisfies the requirement files, and no
pip run in the release workflow, the macOS base-Python setup or the audit fetches
anything without ``--require-hashes``. The macOS cryptography and PySide build
venvs are covered separately.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import types
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "packaging" / "release-lock.txt"
LOCK_INPUT = ROOT / "packaging" / "release-lock.in"
CONSTRAINTS = ROOT / "packaging" / "release-constraints.txt"
WORKFLOW = ROOT / ".github" / "workflows" / "desktop-release.yml"
RUNTIME_PACKAGING = ROOT / "packaging" / "macos" / "runtime-packaging-lock.txt"
REQUIREMENT_FILES = ("requirements.txt", "requirements-gui.txt", "requirements-ocr.txt", "requirements-rag.txt")
LOCK_COMMAND = (
    "uv pip compile --no-config packaging/release-lock.in --universal --python-version 3.13 "
    "--generate-hashes --only-binary :all: -o packaging/release-lock.txt"
)
AUDIT_LOCK = ROOT / "packaging" / "audit-tool-lock.txt"
AUDIT_LOCK_COMMAND = (
    "uv pip compile --no-config packaging/audit-tool-lock.in --universal --python-version 3.10 "
    "--generate-hashes --only-binary :all: -o packaging/audit-tool-lock.txt"
)
# Pythons that run packaging/dependency_audit.py: the macOS binding build venv,
# CI and the release runtime.
AUDIT_PYTHONS = ("3.10.11", "3.12.13", "3.13.15")
_COMMON = {
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
    "python_version": "3.13",
    "python_full_version": "3.13.15",
    "platform_release": "",
    "platform_version": "",
    "implementation_version": "3.13.15",
}
TARGETS = {
    "windows-x64": {**_COMMON, "os_name": "nt", "sys_platform": "win32", "platform_system": "Windows", "platform_machine": "AMD64"},
    "linux-x64": {**_COMMON, "os_name": "posix", "sys_platform": "linux", "platform_system": "Linux", "platform_machine": "x86_64"},
    "macos-arm64": {**_COMMON, "os_name": "posix", "sys_platform": "darwin", "platform_system": "Darwin", "platform_machine": "arm64"},
    "macos-x64": {**_COMMON, "os_name": "posix", "sys_platform": "darwin", "platform_system": "Darwin", "platform_machine": "x86_64"},
}
# Constraint pins that the runtime install never reaches: pip comes from the
# hash-verified packaging/bootstrap_pip.py; wheel is not a dependency of anything
# the lock installs.
NOT_IN_LOCK = {"pip", "wheel"}
_HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")


def _entries(text: str) -> list[tuple[Requirement, list[str]]]:
    """Return each requirement of a pip requirements file with its hashes."""
    logical: list[str] = []
    pending = ""
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line and not pending:
            continue
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        logical.append((pending + line).strip())
        pending = ""
    assert not pending, "requirements file ends inside a continued line"
    entries = []
    for line in filter(None, logical):
        assert not line.startswith("-"), f"option line in a hash lock: {line!r}"
        hashes = _HASH.findall(line)
        spec = _HASH.sub("", line)
        assert "--" not in spec, f"unexpected option in {line!r}"
        entries.append((Requirement(spec.strip()), hashes))
    return entries


def _environment(target: str, python: str = "3.13.15") -> dict[str, str]:
    major_minor = ".".join(python.split(".")[:2])
    return {**TARGETS[target], "python_version": major_minor, "python_full_version": python,
            "implementation_version": python}


def _applies(requirement: Requirement, target: str, python: str = "3.13.15") -> bool:
    return requirement.marker is None or requirement.marker.evaluate(_environment(target, python))


def _pinned(requirement: Requirement) -> str:
    specifiers = list(requirement.specifier)
    assert len(specifiers) == 1 and specifiers[0].operator == "==", f"{requirement} is not ==-pinned"
    assert "*" not in specifiers[0].version, f"{requirement} uses a wildcard pin"
    return specifiers[0].version


def _lock_for(target: str, lock: Path = LOCK, python: str = "3.13.15") -> dict[str, tuple[str, list[str]]]:
    pins: dict[str, tuple[str, list[str]]] = {}
    for requirement, hashes in _entries(lock.read_text(encoding="utf-8")):
        if _applies(requirement, target, python):
            name = canonicalize_name(requirement.name)
            assert name not in pins, f"{name} is pinned twice for {target} on Python {python}"
            pins[name] = (_pinned(requirement), hashes)
    return pins


def _input_requirements() -> list[Requirement]:
    requirements = []
    for line in LOCK_INPUT.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "-r ", "-c ")):
            requirements.append(Requirement(line))
    for name in REQUIREMENT_FILES:
        requirements.extend(requirement for requirement, _ in _entries((ROOT / name).read_text(encoding="utf-8")))
    return requirements


@pytest.mark.parametrize("lock", [LOCK, AUDIT_LOCK], ids=lambda path: path.name)
def test_every_lock_entry_is_pinned_with_sha256_hashes(lock):
    entries = _entries(lock.read_text(encoding="utf-8"))
    assert len(entries) > 20
    for requirement, hashes in entries:
        _pinned(requirement)
        assert hashes, f"{requirement} has no --hash=sha256"
        assert len(set(hashes)) == len(hashes), f"{requirement} repeats a hash"
        assert not requirement.extras and requirement.url is None, f"{requirement} is not a plain index pin"


def test_lock_file_is_the_uv_output_of_its_inputs():
    raw = LOCK.read_bytes()
    assert b"\r" not in raw
    header = raw.decode("utf-8").splitlines()[:2]
    assert header == ["# This file was autogenerated by uv via the following command:", f"#    {LOCK_COMMAND}"]
    inputs = LOCK_INPUT.read_text(encoding="utf-8").splitlines()
    for name in REQUIREMENT_FILES:
        assert f"-r ../{name}" in inputs
    assert "-c release-constraints.txt" in inputs
    assert sorted(path.name for path in ROOT.glob("requirements*.txt")) == sorted(REQUIREMENT_FILES)


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_lock_satisfies_every_direct_requirement_on_each_target(target):
    pins = _lock_for(target)
    for requirement in _input_requirements():
        if not _applies(requirement, target):
            continue
        name = canonicalize_name(requirement.name)
        assert name in pins, f"{requirement} has no lock pin for {target}"
        assert requirement.specifier.contains(pins[name][0], prereleases=True), (
            f"lock pins {name}=={pins[name][0]} for {target}, outside {requirement}"
        )


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_lock_agrees_with_release_constraints_on_each_target(target):
    pins = _lock_for(target)
    for requirement, _ in _entries(CONSTRAINTS.read_text(encoding="utf-8")):
        if not _applies(requirement, target):
            continue
        name = canonicalize_name(requirement.name)
        if name in NOT_IN_LOCK:
            assert name not in pins, f"{name} is now locked: drop it from NOT_IN_LOCK"
            continue
        if name in pins:
            assert pins[name][0] == _pinned(requirement), f"{name}: lock {pins[name][0]} vs constraint {requirement}"


def test_every_release_constraint_reaches_the_lock_somewhere():
    locked = {canonicalize_name(r.name) for r, _ in _entries(LOCK.read_text(encoding="utf-8"))}
    constrained = {canonicalize_name(r.name) for r, _ in _entries(CONSTRAINTS.read_text(encoding="utf-8"))}
    assert constrained - locked == NOT_IN_LOCK


def test_verified_preinstalls_agree_with_the_lock():
    """Wheels installed before the lock stay, so they must carry the locked pin."""
    for target in ("windows-x64", "macos-x64"):
        assert _lock_for(target)["packaging"][0] == "26.3"
    runtime = _entries(RUNTIME_PACKAGING.read_text(encoding="utf-8"))
    assert len(runtime) == 1
    requirement, hashes = runtime[0]
    version, locked_hashes = _lock_for("macos-x64")["packaging"]
    assert canonicalize_name(requirement.name) == "packaging" and _pinned(requirement) == version
    assert hashes and set(hashes) <= set(locked_hashes)
    rows = json.loads((ROOT / "packaging" / "windows" / "pillow-inputs.json").read_text(encoding="utf-8"))
    parents = [row for row in _json_rows(rows) if row.get("name") in {"packaging", "brotli", "Brotli"}]
    assert len(parents) == 2
    for row in parents:
        version, locked_hashes = _lock_for("windows-x64")[canonicalize_name(row["name"])]
        assert row["version"] == version and row["sha256"] in locked_hashes, row["name"]
    for target in TARGETS:
        assert _lock_for(target)["pillow"][0] == "13.0.0"
    assert _lock_for("macos-x64")["cryptography"][0] == "51.0.1"


def _json_rows(value):
    if isinstance(value, dict):
        if "name" in value and "sha256" in value:
            yield value
        for item in value.values():
            yield from _json_rows(item)
    elif isinstance(value, list):
        for item in value:
            yield from _json_rows(item)


# Any pip run that can fetch or build distributions, however pip and its options are
# spelled (pip, pip3, pip3.13, pip.exe; options with or without separate values): a pip
# word followed later on the same logical line by a fetching subcommand word.
_PIP_FETCH = re.compile(
    r"(?<![\w-])pip(?:\d+(?:\.\d+)*)?(?![\w-]).*?(?<![\w-])(?:install|download|wheel)(?![\w-])"
)
_RUN = re.compile(r"^(\s*)(?:- )?run:\s*(.*)$")
# A YAML block scalar header: | or >, with an optional indentation and chomping indicator.
_BLOCK = re.compile(r"^([|>])(?:[+-]?[1-9]?|[1-9][+-])(?:\s+#.*)?$")
LOCK_INSTALL = "python -m pip install --only-binary=:all: --require-hashes -r packaging/release-lock.txt"
WORKFLOW_PIP = [
    '"$RUNTIME_PYTHON" -m pip install --only-binary=:all: --require-hashes -r packaging/macos/runtime-packaging-lock.txt',
    LOCK_INSTALL,
    "python -m pip install --only-binary=:all: --no-index --no-deps --find-links build/security-cryptography/wheelhouse "
    "--require-hashes -r build/security-cryptography/cryptography-lock.txt",
    LOCK_INSTALL,
]


def _run_scripts(workflow_text: str) -> list[str]:
    """Return each step's ``run`` script, folded (``>``) blocks joined as YAML does."""
    lines = workflow_text.splitlines()
    scripts, index = [], 0
    while index < len(lines):
        match = _RUN.match(lines[index])
        index += 1
        if not match:
            continue
        indent, value = len(match.group(1)), match.group(2).strip()
        block = _BLOCK.match(value)
        if not block:
            scripts.append(value)
            continue
        body = []
        while index < len(lines) and (not lines[index].strip() or len(lines[index]) - len(lines[index].lstrip()) > indent):
            body.append(lines[index].strip())
            index += 1
        scripts.append(" ".join(filter(None, body)) if block.group(1) == ">" else "\n".join(body))
    return scripts


def _fetching_pip_lines(script: str) -> list[str]:
    """Each logical line (backslash continuations joined) of a shell script that runs a fetching pip."""
    return [" ".join(line.split()) for line in re.sub(r"\\\n", " ", script).splitlines() if _PIP_FETCH.search(line)]


def _pip_installs(workflow_text: str) -> list[str]:
    return [command for script in _run_scripts(workflow_text) for command in _fetching_pip_lines(script)]


def test_every_release_workflow_pip_install_requires_hashes():
    commands = _pip_installs(WORKFLOW.read_text(encoding="utf-8"))
    for command in commands:
        assert "--require-hashes" in command, command
        assert not re.search(r"(?:^|\s)-c\s|--constraint", command), command
    # Exact commands: the lock installs keep their dependencies (no --no-deps), so a
    # dependency missing from the lock fails the install.
    assert commands == WORKFLOW_PIP


# Every desktop-release.yml line that mentions pip in any case or spelling, stripped.
# The command scan above parses known shapes; this inventory does not depend on them:
# any new or changed pip line, however it is spelled or continued, fails until reviewed.
WORKFLOW_PIP_MENTIONS = [
    "- name: Bootstrap verified pip before network installs",
    "run: python packaging/bootstrap_pip.py",
    "PIP_CONFIG_FILE: /dev/null",
    "PIP_INDEX_URL: https://pypi.org/simple",
    'PIP_NO_INPUT: "1"',
    '"$RUNTIME_PYTHON" -m pip install --only-binary=:all:',
    LOCK_INSTALL,
    "set -euo pipefail",
    WORKFLOW_PIP[2],
    LOCK_INSTALL,
    "set -euo pipefail",
    "set -euo pipefail",
    "set -euo pipefail",
]


def _pip_mentions(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if re.search(r"(?i)pip", line)]


def test_every_workflow_line_that_mentions_pip_is_reviewed():
    assert _pip_mentions(WORKFLOW.read_text(encoding="utf-8")) == WORKFLOW_PIP_MENTIONS


@pytest.mark.parametrize("snippet", [
    "      - run: python -m pip `\n          install six\n",
    "      - run:\n          python -m pip install six\n",
    "      - run: python -m pip\n          install six\n",
    '      - run: "python -m pip\n          install six"\n',
    "      - run: &a |\n          python -m pip install six\n",
    "      - run: !!str |\n          python -m pip install six\n",
    '      - "run": python -m pip install six\n',
    "      - { run: python -m pip install six }\n",
    "      - run : python -m pip install six\n",
    "      - run: python -mpip install six\n",
    "      - run: PIP.EXE install six\n",
])
def test_pip_inventory_sees_spellings_the_command_scan_does_not(snippet):
    workflow = WORKFLOW.read_text(encoding="utf-8").replace("    steps:\n", "    steps:\n" + snippet, 1)
    assert workflow.count(snippet) == 1
    assert _pip_mentions(workflow) != WORKFLOW_PIP_MENTIONS


def test_pip_install_scan_sees_every_spelling_of_a_fetching_pip_run():
    workflow = (
        "jobs:\n  build:\n    steps:\n"
        "      - run: >-\n          python -m pip install\n          six==1.17.0\n"
        "      - run: |\n          python -m pip install \\\n            six==1.17.0\n"
        "          python -m pip --isolated install six==1.17.0\n"
        "      - name: inline\n        run: pip3 download six==1.17.0\n"
        "      - run: python -m pip wheel six==1.17.0\n"
        "      - run: python -m pip check\n"
        '      - run: |+\n          python -m pip --python "$RUNTIME_PYTHON" install six==1.17.0\n'
        "      - run: >+\n          pip --cache-dir d\n          install six==1.17.0\n"
        "      - run: |2  # indented\n          pip3.13 install six==1.17.0\n"
        "      - run: |-\n          pip.exe install six==1.17.0\n"
        "          python packaging/bootstrap_pip.py\n          python -m pip-audit --strict\n"
        "          python -m pip freeze --all\n"
    )
    assert _pip_installs(workflow) == [
        "python -m pip install six==1.17.0", "python -m pip install six==1.17.0",
        "python -m pip --isolated install six==1.17.0", "pip3 download six==1.17.0",
        "python -m pip wheel six==1.17.0",
        'python -m pip --python "$RUNTIME_PYTHON" install six==1.17.0',
        "pip --cache-dir d install six==1.17.0", "pip3.13 install six==1.17.0",
        "pip.exe install six==1.17.0",
    ]


RUNTIME_SCRIPT = ROOT / "packaging" / "macos" / "prepare_runtime.sh"
# Every prepare_runtime.sh line that mentions pip in any case or spelling, stripped.
RUNTIME_PIP_MENTIONS = [
    "set -euo pipefail",
    '"$BASE_PYTHON" "$ROOT/packaging/bootstrap_pip.py"',
    'PIP_NO_INPUT=1 "$BASE_PYTHON" -m pip install --only-binary=:all: --require-hashes \\',
    'PIP_CONSTRAINT="$ROOT/packaging/release-constraints.txt" PIP_REQUIRE_HASHES=1 PIP_NO_INPUT=1 \\',
    '"$RUNTIME_PYTHON" "$ROOT/packaging/bootstrap_pip.py"',
    '"$RUNTIME_PYTHON" -m pip --version >/dev/null',
]


def test_every_prepare_runtime_line_that_mentions_pip_is_reviewed():
    assert _pip_mentions(RUNTIME_SCRIPT.read_text(encoding="utf-8")) == RUNTIME_PIP_MENTIONS


@pytest.mark.parametrize("line", [
    '"$RUNTIME_PYTHON" -mpip install requests',
    '"$RUNTIME_PYTHON" -m PIP install requests',
    '"$RUNTIME_PYTHON" -m pip \\\n  install requests',
])
def test_runtime_pip_inventory_sees_spellings_the_command_scan_does_not(line):
    anchor = '"$RUNTIME_PYTHON" -m pip --version >/dev/null\n'
    script = RUNTIME_SCRIPT.read_text(encoding="utf-8").replace(anchor, anchor + line + "\n", 1)
    assert script.count(line) == 1
    assert _pip_mentions(script) != RUNTIME_PIP_MENTIONS


def test_macos_base_python_certifi_comes_from_the_hash_lock():
    """Python.org's Install Certificates.command runs pip; it must find certifi already verified."""
    script = RUNTIME_SCRIPT.read_text(encoding="utf-8")
    flat = " ".join(re.sub(r"\\\n", " ", script).split())
    install = '"$BASE_PYTHON" -m pip install --only-binary=:all: --require-hashes -r "$ROOT/packaging/macos/runtime-certifi-lock.txt"'
    command = 'PIP_CONSTRAINT="$ROOT/packaging/release-constraints.txt" PIP_REQUIRE_HASHES=1 PIP_NO_INPUT=1 /bin/sh "$CERTIFICATES_COMMAND"'
    assert flat.count(install) == 1 and flat.count(command) == 1
    assert flat.index('packaging/bootstrap_pip.py"') < flat.index(install) < flat.index(command)
    fetching = _fetching_pip_lines(script)
    assert len(fetching) == 1 and install in fetching[0], fetching
    (requirement, hashes), = _entries((ROOT / "packaging" / "macos" / "runtime-certifi-lock.txt").read_text(encoding="utf-8"))
    for target in ("macos-arm64", "macos-x64"):
        version, locked = _lock_for(target)["certifi"]
        assert canonicalize_name(requirement.name) == "certifi" and _pinned(requirement) == version
        assert hashes and set(hashes) <= set(locked)


def _load_audit():
    spec = importlib.util.spec_from_file_location("dependency_audit_lock_under_test", ROOT / "packaging" / "dependency_audit.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_audit_tool_lock_is_the_uv_output_of_its_inputs():
    raw = AUDIT_LOCK.read_bytes()
    assert b"\r" not in raw
    assert raw.decode("utf-8").splitlines()[:2] == [
        "# This file was autogenerated by uv via the following command:", f"#    {AUDIT_LOCK_COMMAND}",
    ]
    inputs = [line for line in (ROOT / "packaging" / "audit-tool-lock.in").read_text(encoding="utf-8").splitlines()
              if line and not line.startswith("#")]
    assert inputs == ["-c release-constraints.txt", f"pip-audit=={_load_audit().AUDITOR_VERSION}"]


@pytest.mark.parametrize("python", AUDIT_PYTHONS)
@pytest.mark.parametrize("target", sorted(TARGETS))
def test_audit_tool_lock_agrees_with_constraints_and_the_pinned_auditor(target, python):
    pins = _lock_for(target, AUDIT_LOCK, python)
    assert pins["pip-audit"][0] == _load_audit().AUDITOR_VERSION
    for requirement, _ in _entries(CONSTRAINTS.read_text(encoding="utf-8")):
        name = canonicalize_name(requirement.name)
        if _applies(requirement, target, python) and name in pins:
            assert pins[name][0] == _pinned(requirement), f"{name}: audit lock {pins[name][0]} vs {requirement}"
    bootstrap = importlib.util.spec_from_file_location("bootstrap_pip_lock_under_test", ROOT / "packaging" / "bootstrap_pip.py")
    assert bootstrap is not None and bootstrap.loader is not None
    helper = importlib.util.module_from_spec(bootstrap)
    bootstrap.loader.exec_module(helper)
    # The tool venv's pip comes from bootstrap_pip.py first and must satisfy the lock as is.
    assert pins["pip"][0] == helper.PIP_VERSION and helper.PIP_WHEEL_SHA256 in pins["pip"][1]


def _fake_auditor(audit, monkeypatch, *, install_returncode=0):
    """Fake the tool venv's creation and pip runs; return the recorded calls."""
    calls = {"created": [], "commands": []}

    class FakeBuilder:
        def __init__(self, **options):
            self.options = options

        def create(self, path):
            calls["created"].append((Path(path), self.options))
            # clear=True empties the venv, marker included.
            for child in sorted(Path(path).rglob("*"), reverse=True) if Path(path).exists() else ():
                child.unlink() if child.is_file() else child.rmdir()
            python = Path(path) / ("Scripts/python.exe" if audit.os.name == "nt" else "bin/python")
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text("", encoding="utf-8")

    def fake_run(command, *, cwd, env, timeout=600):
        calls["commands"].append(command)
        stdout = audit.AUDITOR_VERSION + "\n" if "-I" in command else ""
        returncode = install_returncode if "install" in command else 0
        return types.SimpleNamespace(returncode=returncode, stdout=stdout)

    monkeypatch.setattr(audit.venv, "EnvBuilder", FakeBuilder)
    monkeypatch.setattr(audit, "_run", fake_run)
    return calls


def test_auditor_tool_installs_only_from_the_hash_lock(tmp_path, monkeypatch):
    audit = _load_audit()
    calls = _fake_auditor(audit, monkeypatch)
    tool = tmp_path / "work" / "tool-venv" / ("Scripts/python.exe" if audit.os.name == "nt" else "bin/python")
    assert audit._auditor_python(ROOT, tmp_path / "work") == tool
    installs = [command for command in calls["commands"] if "install" in command]
    assert len(installs) == 1
    install = installs[0]
    assert "--require-hashes" in install and "--no-deps" not in install
    assert install[install.index("-r") + 1] == str(ROOT / "packaging" / "audit-tool-lock.txt")
    assert "-c" not in install and not any(arg.startswith("pip-audit") for arg in install)


def test_auditor_tool_venv_is_reused_only_when_this_lock_filled_it(tmp_path, monkeypatch):
    """A tool venv left by an unhashed install or another lock is rebuilt empty, not trusted."""
    audit = _load_audit()
    work = tmp_path / "work"
    tool = work / "tool-venv"
    python = tool / ("Scripts/python.exe" if audit.os.name == "nt" else "bin/python")
    marker = tool / audit.AUDITOR_LOCK_MARKER
    expected = hashlib.sha256(AUDIT_LOCK.read_bytes()).hexdigest().encode("ascii") + b"\n"

    # A venv from before the lock (no marker): rebuilt with clear=True, then marked.
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    calls = _fake_auditor(audit, monkeypatch)
    audit._auditor_python(ROOT, work)
    assert calls["created"] == [(tool, {"with_pip": True, "clear": True})]
    assert marker.read_bytes() == expected

    # The same lock: reused as is.
    calls = _fake_auditor(audit, monkeypatch)
    audit._auditor_python(ROOT, work)
    assert calls["created"] == []

    # Filled from another lock: rebuilt again.
    marker.write_bytes(b"0" * 64 + b"\n")
    calls = _fake_auditor(audit, monkeypatch)
    audit._auditor_python(ROOT, work)
    assert calls["created"] == [(tool, {"with_pip": True, "clear": True})]
    assert marker.read_bytes() == expected

    # A failed install leaves no marker, so the next run rebuilds.
    marker.unlink()
    calls = _fake_auditor(audit, monkeypatch, install_returncode=1)
    with pytest.raises(audit.DependencyAuditError, match="pinned isolated pip-audit"):
        audit._auditor_python(ROOT, work)
    assert len(calls["created"]) == 1 and not marker.exists()


def test_complete_recovery_suites_install_only_the_hash_lock():
    text = (ROOT / ".github" / "workflows" / "recovery-regressions.yml").read_text(encoding="utf-8")
    for job, python in (("selected-recovery:", "python"),):
        body = re.split(r"(?m)^  (?=\S)", text.split(f"\n  {job}\n", 1)[1])[0]
        installs = [line.strip().removeprefix("run: ") for line in body.splitlines() if "pip install" in line]
        assert installs == [LOCK_INSTALL.replace("python", python, 1)], job
    # Without the pytest-subtests plugin, the locked pytest must report subtests itself.
    for target in ("windows-x64", "linux-x64"):
        assert int(_lock_for(target)["pytest"][0].split(".")[0]) >= 9


def test_windows_pillow_cache_fingerprint_covers_the_audit_tool_lock():
    """The Pillow build audits before compiling, so its cache key hashes what the audit installs."""
    import ast

    tree = ast.parse((ROOT / "packaging" / "windows" / "prepare_pillow.py").read_text(encoding="utf-8"))
    function = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "cache_fingerprint")
    names = {node.value for node in ast.walk(function) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert {"dependency_audit.py", "audit-tool-lock.txt"} <= names
