# core/app/runtime/child_run_options.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Option policy for commands that create a child run from a parent run.

The checks ask the parser which options the command line gave, never raw
``sys.argv`` spellings, so neither an argparse abbreviation (``--freeze-after``
for ``--freeze-after-fetch``) nor an option given at its default value
(``--max-retries 2``) slips past them.  Every refusal happens before the
child directory exists.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
from collections.abc import Sequence

# --remediate-completed preserves the parent's input and frozen configuration.
_REMEDIATION_ALLOWED_DESTS = frozenset({
    "run", "remediate_completed", "agent_identity",
    "manual_review", "manual_review_ref_number",
})

# A fork child inherits its policy from the parent and continues through the
# resume path, which ignores these options or refuses them only after the
# child has been created.
_FORK_REFUSED_DESTS = (
    "accuracy", "style", "mailto", "model", "max_retries", "http_profile",
    "challenge_mode", "ocr_lang", "manual_review", "manual_review_ref_number",
    "verify_table_citations",
)
# A Verify child whose policy skips Verify would be a completed "Verify child"
# that never verified anything.
_VERIFY_FORK_REFUSED_DESTS = ("no_fetch", "references_only")


def _option_label(parser: argparse.ArgumentParser, dest: str) -> str:
    for action in parser._actions:  # noqa: SLF001 - argparse exposes no public lookup
        if action.dest == dest and action.option_strings:
            return max(action.option_strings, key=len)
    return dest


def given_dests(parser: argparse.ArgumentParser, argv: Sequence[str]) -> tuple[str, ...]:
    """Destinations of the options ``argv`` gives, whatever their value, in order.

    ``argv`` is parsed again with every default suppressed: argparse then sets
    only the destinations an argument named.  The defaults are restored before
    returning.
    """
    defaults = [(action, action.default) for action in parser._actions]  # noqa: SLF001
    try:
        for action, _default in defaults:
            action.default = argparse.SUPPRESS
        return tuple(vars(parser.parse_args(list(argv))))
    finally:
        for action, default in defaults:
            action.default = default


def _given(parser: argparse.ArgumentParser, given: tuple[str, ...], dests) -> list[str]:
    return [_option_label(parser, dest) for dest in dests if dest in given]


def remediation_option_violations(
    parser: argparse.ArgumentParser, argv: Sequence[str],
) -> list[str]:
    """Return every option other than the remediation selectors that was given."""
    given = given_dests(parser, argv)
    return _given(parser, given, [dest for dest in given if dest not in _REMEDIATION_ALLOWED_DESTS])


def fork_option_violations(
    parser: argparse.ArgumentParser, argv: Sequence[str], *, verify_child: bool,
) -> list[str]:
    """Return options a fork command would drop or refuse after creating the child."""
    dests = _FORK_REFUSED_DESTS + (_VERIFY_FORK_REFUSED_DESTS if verify_child else ())
    return _given(parser, given_dests(parser, argv), dests)


def refuse_rerun_without_keys(args: argparse.Namespace) -> None:
    """Refuse "Verify again" for a missing key while no child exists yet.

    The child would refuse with the same words, but only once created, and it
    would stay behind unfinished.  Whatever else is wrong with the parent is
    left to the fork itself.
    """
    if not (args.fork_completed_verify or args.fork_reference_only_fetch):
        return
    from core.app.phases.verify import _verify_config_error_message
    from core.infra.db import RunRepository
    from core.search.keys import require_web_search_key_for
    from core.verify.claim_evidence import ClaimEvidenceRuntime, ConfigError

    try:
        parent = RunRepository.open_readonly(
            args.fork_completed_verify or args.fork_reference_only_fetch)
        try:
            record = parent.get_run()
            # The web step alone also freezes the settings, and pairs closed
            # without a jury have a state without settings.
            judged = bool(
                parent.get_run_setting("verify_claim_evidence_config") is not None
                and parent.current_verification_pair_states())
            backends = parent.get_run_setting("verify_backends")
        finally:
            parent.close()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return
    if (record.status, record.phase) != ("completed", "done"):
        return
    require_web_search_key_for(record.accuracy)
    # A parent that judged nothing gives its child nothing to judge, and a
    # references-only parent's child fetches before it can need the key.
    if not (args.fork_completed_verify and judged):
        return
    try:
        ClaimEvidenceRuntime.check_provider_keys(os.environ, backends)
    except ConfigError as exc:
        raise SystemExit(_verify_config_error_message(exc)) from None
