#!/usr/bin/env python3
# adapters/claude-code/hooks/citation_verify_stop.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
citation_verify_stop.py — Claude Code Stop hook. Two jobs, both from OUTSIDE the agent:

  A. Completion: a run that exists must pass the gate before the turn can end. Gate red →
     block (the agent must `run.py --resume`); gate green → sign the report and allow.
  B. Coverage of the "never launched it" case: if citation_arm.py armed a verification task
     (sentinel from the USER's words) and no run of that manuscript passes the gate (one
     that does is signed and released), the hook itself LAUNCHES the autonomous runner —
     so even "press start" leaves the orchestrator's hands. If it cannot (no manuscript /
     no `claude` CLI), it blocks with instructions.

Wire alongside citation_arm.py in USER-level settings (see settings.example.json), by the
absolute path of an installation the agent's user cannot write, run with `python3 -E -s`.
Provide the signing secret to the HOOK environment only (CITATION_VERIFIER_SIGNING_KEY[_FILE]).
The hook runs as the agent's own OS user, so a key file it can read binds the agent only if
the agent's tools are denied that path; otherwise CI is the signing boundary.
The key goes only to the run.py of the installation this hook was loaded from, and only when
nothing in or above it, nor the interpreter's import path, is owned or writable by this
user; otherwise the hook blocks (fail closed) and never runs the project's run.py with the
key. Runs it launches itself get no key and carry
--agent-identity claude-code. The hook always exits 0; the decision travels as JSON on
stdout. stdlib-only.
"""
import glob
import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys


AGENT_IDENTITY = "claude-code"
_START = ("--agent-identity", AGENT_IDENTITY, "--autonomous", "--input")
_KEY_VARIABLES = ("CITATION_VERIFIER_SIGNING_KEY", "CITATION_VERIFIER_SIGNING_KEY_FILE")
# os.access cannot see Windows ACLs, so there non-writability cannot be shown.
_ACCESS_CANNOT_SHOW_ACLS = os.name == "nt"


# --------------------------------------------------------------------------- #
#  helpers                                                                     #
# --------------------------------------------------------------------------- #

def _pkg_dir(cwd):
    """Where the runs live: a checkout in the working dir, else the working dir itself."""
    for base in (cwd, os.path.join(cwd, "citation-verifier")):
        if os.path.isfile(os.path.join(base, "run.py")):
            return base
    return cwd


def _install_root():
    """The installation this hook was loaded from: the only runner that may get the key."""
    here = os.path.dirname(os.path.realpath(__file__))
    return os.path.realpath(os.path.join(here, "..", "..", ".."))


_REMEDY = ("The turn stays blocked until a human installs the verifier where the agent's "
           "user neither owns nor can write anything, runs its hooks from user-level "
           "settings with `python3 -E -s`, and keeps the key in the Stop hook only.")
_WINDOWS_REMEDY = ("The turn stays blocked: on native Windows a keyed Stop hook always "
                   "blocks. A human runs the hooks inside WSL against an installation and "
                   "interpreter owned by root there, or gates in CI instead.")


class _Untrusted(Exception):
    """The signing key would reach code the agent's user can change."""

    def __init__(self, reason, remedy=_REMEDY):
        super().__init__(reason)
        self.remedy = remedy


class _NotInstalled(_Untrusted):
    """The hook was copied out of an installation: there is no runner to trust at all."""


def _key_configured():
    return any(os.environ.get(name) for name in _KEY_VARIABLES)


def _ours(path):
    """This user owns ``path`` (so it may chmod it back) or may write it now."""
    return os.stat(path).st_uid == os.geteuid() or os.access(path, os.W_OK)


def _replaceable_ancestor(root):
    """An ancestor that would let this user rename ``root`` away and put another in place.

    A sticky ancestor allows that only for entries this user owns or could create; a
    missing ancestor is passed over, since whoever may create it is decided above it."""
    child, parent = root, os.path.dirname(root)
    while parent != child:
        if os.path.islink(child) and os.lstat(child).st_uid == os.geteuid():
            return child
        if not os.path.lexists(parent):
            child, parent = parent, os.path.dirname(parent)
            continue
        if os.stat(parent).st_uid == os.geteuid() or (
            os.access(parent, os.W_OK) and (
                not os.stat(parent).st_mode & stat.S_ISVTX
                or not os.path.lexists(child)
                or os.lstat(child).st_uid == os.geteuid()
            )
        ):
            return parent
        child, parent = parent, os.path.dirname(parent)
    return None


def _changeable_entry(root):
    """A directory or file in ``root`` this user owns or may write, or None.

    Symlinked directories are followed once, and every link is judged hop by hop (a
    dangling one counts when this user could create its target); a directory that cannot
    be listed cannot be shown clean, so it counts too."""
    if not os.path.lexists(root):
        return None
    if not os.path.isdir(root):
        return root if _ours(root) else None

    def unlistable(exc):
        raise _Untrusted(f"{exc.filename} cannot be listed, so it cannot be shown clean")

    seen = set()
    for dirpath, dirnames, filenames in os.walk(root, onerror=unlistable, followlinks=True):
        real = os.path.realpath(dirpath)
        if real in seen:
            dirnames[:] = []
            continue
        seen.add(real)
        if _ours(dirpath):
            return dirpath
        for name in filenames:
            path = os.path.join(dirpath, name)
            if os.path.exists(path) and _ours(path):
                return path
        for name in filenames + dirnames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path):
                changeable = _lexical_changeable(path)
                if changeable is not None:
                    return changeable
    return None


def _writable_path(path):
    """A path in or above ``path`` this user could change, or None (POSIX only)."""
    path = os.path.realpath(path)
    return _replaceable_ancestor(path) or _changeable_entry(path)


_MAX_LINK_HOPS = 40


def _lexical_changeable(path):
    """A place this user could change on the way the OS walks ``path`` (POSIX only).

    Each component is checked where it sits, and every link met is followed hop by hop,
    so a chain is judged at each link and each folder holding one, not only at its first
    link and its final target."""
    if not os.path.isabs(path):
        path = os.path.join(os.getcwd(), path)
    pending = [part for part in path.split("/") if part]
    resolved, hops = "/", 0
    while pending:
        name = pending.pop(0)
        if name == ".":
            continue
        if name == "..":
            resolved = os.path.dirname(resolved)
            continue
        candidate = os.path.join(resolved, name)
        changeable = _replaceable_ancestor(candidate)
        if changeable is not None:
            return changeable
        if not os.path.islink(candidate):
            resolved = candidate
            continue
        hops += 1
        if hops > _MAX_LINK_HOPS:
            raise _Untrusted(f"{path} goes through too many links")
        target = os.readlink(candidate)
        if target.startswith("/"):
            resolved = "/"
        pending[:0] = [part for part in target.split("/") if part]
    return None


def _child_argv(*args):
    return [sys.executable, "-E", "-s", "-X", "utf8", *args]


def _keyless_environment():
    return {k: v for k, v in os.environ.items() if k not in _KEY_VARIABLES}


def _interpreter_paths(root):
    """The interpreter and every sys.path entry the ``-E -s`` runner will import from.

    Read from the interpreter itself, without the key, so .pth additions count."""
    probe = subprocess.run(
        _child_argv("-c", "import json, sys; print(json.dumps(sys.path[1:]))"),
        cwd=root, env=_keyless_environment(), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    try:
        entries = json.loads(probe.stdout) if probe.returncode == 0 else None
    except ValueError:
        entries = None
    if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
        raise _Untrusted("the hook's interpreter would not report its import path")
    return list(dict.fromkeys([sys.executable, *(entry for entry in entries if entry)]))


_TRUST = []  # one check per hook process; the check-then-run window is inherent


def _trusted_runner():
    """run.py of the hook's own installation, checked before it may receive the key."""
    if not _TRUST:
        try:
            _TRUST.append(_check_trust())
        except _Untrusted as exc:
            _TRUST.append(exc)
    if isinstance(_TRUST[0], _Untrusted):
        raise _TRUST[0]
    return _TRUST[0]


def _hook_isolated():
    """The hook itself ignores PYTHON* settings and the user site (``-E -s``)."""
    return bool(sys.flags.ignore_environment and sys.flags.no_user_site)


def _check_trust():
    root = _install_root()
    runner = os.path.join(root, "run.py")
    if not os.path.isfile(runner):
        raise _NotInstalled(f"the hook's installation {root} has no run.py")
    if _key_configured():
        if _ACCESS_CANNOT_SHOW_ACLS:
            raise _Untrusted("on Windows the hook cannot show that its installation is "
                             "out of the agent's reach", _WINDOWS_REMEDY)
        if not _hook_isolated():
            raise _Untrusted("the hook itself holds the key, so its interpreter must run "
                             "with -E -s (it would load user site and PYTHON* settings)")
        paths = _interpreter_paths(root)
        for path in (root, *paths):
            changeable = _writable_path(path)
            if changeable is not None:
                raise _Untrusted(f"{changeable} can be changed by the agent's user")
        for path in dict.fromkeys((sys.executable, __file__, *paths)):  # as given, link by link
            changeable = _lexical_changeable(path)
            if changeable is not None:
                raise _Untrusted(f"{changeable} can be changed by the agent's user")
    return root, runner


def _cli(pkg, args):
    """Gate and signing: only the trusted runner, the key only when that is shown."""
    root, runner = _trusted_runner()
    argv = _child_argv(runner, *args) if _key_configured() else [sys.executable, runner, *args]
    p = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout or "", p.stderr or ""


def _launch(pkg, args):
    """A run the hook starts itself: the hook's runner, in the project, without the key."""
    _root, runner = _trusted_runner()
    p = subprocess.run([sys.executable, runner, *args], cwd=pkg, env=_keyless_environment(),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout or "", p.stderr or ""


def _run_command(*args):
    """Render the hook installation's runner command for the OS that executes this hook."""
    argv = [sys.executable, os.path.join(_install_root(), "run.py"), *args]
    if os.name != "nt":
        return shlex.join(argv)
    rendered = " ".join(_windows_argument(value) for value in argv)
    if subprocess.list2cmdline([sys.executable]).startswith('"'):
        rendered = "& " + rendered
    return rendered


def _windows_argument(value):
    rendered = subprocess.list2cmdline([value])
    if ("<" in value or ">" in value) and rendered == value:
        return f'"{value}"'
    return rendered


def _verify(pkg, run_rel, require_sig=False):
    args = ["verify", "--run", os.path.join(pkg, run_rel)]
    if require_sig:
        args.append("--require-signature")
    try:
        rc, out, err = _cli(pkg, args)
    except _Untrusted:
        raise
    except Exception as exc:
        return {"ok": False, "failures": ["verify invocation failed: " + str(exc)], "info": {}}
    try:
        result = json.loads(out)
    except Exception:
        return {"ok": False, "failures": [err.strip() or "verify_run emitted invalid JSON"], "info": {}}
    if not isinstance(result, dict):
        return {"ok": False, "failures": ["verify_run emitted non-object JSON"], "info": {}}
    if rc != 0 or type(result.get("ok")) is not bool:
        return {"ok": False, "failures": result.get("failures") or
                [err.strip() or "verify_run returned an invalid result"], "info": result.get("info", {})}
    return result


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _runs(pkg):
    # A run dir is DB-native: SQLite (run.sqlite) is the system of record, no parse.json.
    return [d for d in glob.glob(os.path.join(pkg, "runs", "*"))
            if os.path.isfile(os.path.join(d, "run.sqlite"))]


def _manuscript_sha(run):
    # Read the manuscript sha from run.sqlite (run.input_sha256), read-only so a mere
    # detection pass never migrates or writes the user's run DB. Best-effort: any error
    # (missing/locked/malformed DB) returns None rather than crashing the Stop event.
    try:
        con = sqlite3.connect(f"file:{os.path.join(run, 'run.sqlite')}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT input_sha256 FROM run LIMIT 1").fetchone()
        finally:
            con.close()
        return row[0] if row else None
    except Exception:
        return None


def _run_identity(run):
    """(initial_origin, agent_identity) recorded in the run, or None when unreadable."""
    try:
        con = sqlite3.connect(f"file:{os.path.join(run, 'run.sqlite')}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT initial_origin, agent_identity FROM execution_assurance "
                              "WHERE singleton=1").fetchone()
        finally:
            con.close()
        return (row[0], row[1]) if row else None
    except Exception:
        return None


def _resume_instruction(run):
    """How this run can be resumed from here; claude-code never claims another identity."""
    command = "`" + _run_command("--run", run, "--resume", "--agent-identity",
                                 AGENT_IDENTITY) + "`"
    recorded = _run_identity(run)
    if recorded is None or recorded[1] == AGENT_IDENTITY:
        return "Resume: " + command + "."
    if recorded[1] is not None:
        return ("This run belongs to agent identity " + repr(recorded[1]) + "; you cannot "
                "resume it as " + AGENT_IDENTITY + ". Ask the human to resume it.")
    return ("This run was started by a human without an agent identity. Resuming it as "
            "you (" + command + ") asks the human, on an interactive terminal, to accept an "
            "unprotected agent continuation: relay that question, never answer it, or ask "
            "the human to resume it.")


def _gated_run_for_sha(pkg, msha):
    """Newest run of this manuscript whose gate passes; the hook signs it before release."""
    cands = [r for r in _runs(pkg) if _manuscript_sha(r) == msha]
    for run in sorted(cands, key=os.path.getmtime, reverse=True):
        rel = os.path.relpath(run, pkg)
        if _verify(pkg, rel).get("ok"):
            return rel
    return None


def _allow():
    print(json.dumps({}))
    sys.exit(0)


def _block(reason):
    print(json.dumps({"decision": "block", "reason": reason}))
    sys.exit(0)


def _state_dir(cwd):
    """Where the armed sentinel lives. Defaults under the project (agent-writable), but a
    deployment can point CITATION_VERIFIER_STATE_DIR at a dir the agent's tools cannot
    write — so the agent cannot delete the sentinel to dodge Job B. citation_arm.py must
    resolve this identically."""
    return (os.environ.get("CITATION_VERIFIER_STATE_DIR")
            or os.path.join(cwd, ".citation_verifier"))


def _sentinel_path(cwd):
    return os.path.join(_state_dir(cwd), "pending.json")


def _clear_sentinel(cwd):
    try:
        os.remove(_sentinel_path(cwd))
    except OSError:
        pass


def _sign_and_allow(pkg, rel, cwd):
    """Gate green: apply the deterministic signature, confirm, then allow."""
    _cli(pkg, ["report", "--run", os.path.join(pkg, rel)])
    if _verify(pkg, rel, require_sig=True).get("ok"):
        _clear_sentinel(cwd)
        _allow()
    if not _key_configured() and _ACCESS_CANNOT_SHOW_ACLS:
        _block("Citation-verifier cannot sign run " + rel + ": the Stop hook has no signing "
               "key, and it releases a turn only on a signed report. On native Windows a "
               "keyed Stop hook always blocks too, so no hook here can release the turn: a "
               "human runs the hooks inside WSL against an installation owned by root there, "
               "with a key, or gates in CI instead.")
    if not _key_configured():
        _block("Citation-verifier cannot sign run " + rel + ": the Stop hook has no signing "
               "key, and it releases a turn only on a signed report. A human sets "
               "CITATION_VERIFIER_SIGNING_KEY[_FILE] in the Stop hook's environment (never "
               "the agent's), with the hooks in an installation the agent cannot change.")
    _block("Citation-verifier could not sign run " + rel + " (signing key misconfigured "
           "in the hook environment). Fix CITATION_VERIFIER_SIGNING_KEY[_FILE], then retry.")


# --------------------------------------------------------------------------- #
#  main                                                                        #
# --------------------------------------------------------------------------- #

def _main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        _block("Citation-verifier hook received invalid JSON input.")
    if not isinstance(payload, dict):
        _block("Citation-verifier hook input must be a JSON object.")
    cwd = payload.get("cwd") or os.getcwd()
    if not isinstance(cwd, str) or not cwd:
        _block("Citation-verifier hook input has an invalid working directory.")
    pkg = _pkg_dir(cwd)
    sentinel = None
    sp = _sentinel_path(cwd)
    if os.path.isfile(sp):
        try:
            with open(sp, encoding="utf-8") as f:
                sentinel = json.load(f)
        except Exception:
            _block("Citation-verifier pending sentinel is unreadable; verification is blocked.")

    # ---- Job B: a verification task was armed from the user's request ----
    if sentinel is not None:
        if not isinstance(sentinel, dict):
            _block("Citation-verifier pending sentinel has an invalid shape; verification is blocked.")
        manuscript = sentinel.get("manuscript")
        if manuscript is not None and (not isinstance(manuscript, str) or not manuscript):
            _block("Citation-verifier pending sentinel has an invalid manuscript; verification is blocked.")
        if manuscript is None:
            _block("A citation-verification task was requested but no manuscript file was "
                   "identified. Provide the manuscript file and run `" +
                   _run_command(*_START, "<manuscript>") +
                   "` before ending the turn.")
        if manuscript and os.path.isfile(manuscript):
            msha = _sha256(manuscript)
            rel = _gated_run_for_sha(pkg, msha)
            if rel:
                _sign_and_allow(pkg, rel, cwd)          # already done → sign, finalise
            if shutil.which("claude"):                  # the hook presses start itself
                _rc, _out, err = _launch(pkg, [
                    "--input", os.path.abspath(manuscript), "--autonomous",
                    "--accuracy", "standard", "--proceed", "--agent-identity", AGENT_IDENTITY,
                ])
                rel = _gated_run_for_sha(pkg, msha)
                if rel:
                    _sign_and_allow(pkg, rel, cwd)
                _block("Auto-launch of the verifier for " + os.path.basename(manuscript) +
                       " did not produce a run that passes the gate. Run it manually: `" +
                       _run_command(*_START, manuscript) +
                       "` and check your `claude` login." +
                       (" Its last error output: " + err.strip()[-600:] if err.strip() else ""))
            _block("This is a citation-verification task with no complete run yet, and no "
                   "`claude` CLI to auto-run it. Execute `" +
                   _run_command(*_START, manuscript) +
                   "` (or fill the interactive slots), then end.")
        else:
            _block("A citation-verification task was requested but its manuscript is not a "
                   "readable file. "
                   "Provide the manuscript file and run `" +
                   _run_command(*_START, "<manuscript>") +
                   "` before ending the turn.")

    # ---- Job A: no armed task — just enforce completeness of an in-flight run ----
    runs = _runs(pkg)
    if not runs:
        _allow()                                        # skill not used → no-op
    run = max(runs, key=os.path.getmtime)
    rel = os.path.relpath(run, pkg)
    result = _verify(pkg, rel)
    if not result.get("ok"):
        fails = "; ".join(result.get("failures", [])) or "the run is incomplete"
        _block("Citation-verifier GATE FAILED for run " + rel + ": " + fails +
               ". You may NOT finish. " + _resume_instruction(run) +
               " Do not hand-write the report; only core.report may produce it.")
    _sign_and_allow(pkg, rel, cwd)


def main():
    try:
        _main()
    except _NotInstalled as exc:
        _block("Citation-verifier's Stop hook is not inside an installation: " + str(exc) +
               ". A human points the user-level hooks at the installed verifier's "
               "adapters/claude-code/hooks.")
    except _Untrusted as exc:
        _block("Citation-verifier will not hand the signing key to code the agent can "
               "change: " + str(exc) + ". " + exc.remedy + " Removing the key does not "
               "help: without it the hook cannot sign, so it never releases a turn.")
    except Exception as exc:
        _block("Citation-verifier hook error: " + str(exc))


if __name__ == "__main__":
    main()
