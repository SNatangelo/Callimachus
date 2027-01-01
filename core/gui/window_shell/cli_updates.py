# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Consent-gated notices for newer vendor CLI releases.

Shortly after the window is first shown, a daemon thread checks every installed
provider CLI (at most once per 24 hours each, see ``cli_setup.updates``) and a
CLI that reports it needs an update is checked at once.  A newer version only
produces a notice with *Update now* and *Later*; an update never starts without
that click.  Offline or any other failure is logged at debug level and silent.
Qt is bound lazily so this module imports without PySide6.
"""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

from core.app.providers.cli_setup import updates
from core.infra.cli_process import ProcessError

_LOG = logging.getLogger(__name__)

STARTUP_DELAY_MS = 1500
# After an update that exited 0 a released helper may still be swapping the
# binary: the version is re-read this many more times, this many seconds apart.
VERIFY_RETRIES = 3
VERIFY_RETRY_SECONDS = 2.0
_ALIASES = {"antigravity": "antigravity_cli"}
# The window, Jury chooser and wizard know the Antigravity CLI as "antigravity".
_GUI_IDS = {"antigravity_cli": "antigravity"}
_NAMES = {
    "codex_cli": "Codex CLI", "claude_cli": "Claude Code",
    "antigravity_cli": "Antigravity CLI",
}


def _format(text, key, default, **fields):
    return text.get(key, default).format(**fields)


@lru_cache(maxsize=None)
def _notifier_class(QtCore):
    class CliUpdateNotifier(QtCore.QObject):
        found = QtCore.Signal(object)
        outcome = QtCore.Signal(str, str, object)

        def __init__(self, window, QtGui, QtWidgets, text, *, state=None,
                     checker=None, reader=None):
            super().__init__(window)
            self._window = window
            self._QtCore = QtCore
            self._QtGui = QtGui
            self._QtWidgets = QtWidgets
            self._text = text
            self._state = state
            self._state_lock = threading.Lock()
            self._checker = checker or updates.check_provider
            self._reader = reader or updates.read_installed
            self._scheduled = False
            self.pending = {}          # provider -> UpdateNotice awaiting a click
            self._updating = {}        # provider -> InstalledCli before the update
            self._claim_lock = threading.Lock()
            self._inflight = set()     # providers with a check running right now
            self._forced = set()       # providers already force-checked in this run
            self._wizards = {}
            self._dialog = None
            self._dialogs = []
            self._deferred = set()     # notices refused by a busy wizard, re-shown later
            self._sessions = set()     # sessions of background reads, cancelled on quit
            self._closing = False
            self._stop = threading.Event()  # set on quit: ends the verify waits
            self.found.connect(self._deliver)
            self.outcome.connect(self._on_outcome)
            window.installEventFilter(self)
            app = QtWidgets.QApplication.instance()
            for signal in (getattr(window, "destroyed", None),
                           getattr(app, "aboutToQuit", None)):
                try:
                    signal.connect(self.shutdown)
                except (AttributeError, RuntimeError, TypeError):
                    pass

        # -- scheduling -------------------------------------------------
        def eventFilter(self, watched, event):
            if (
                not self._scheduled and watched is self._window
                and event.type() == QtCore.QEvent.Type.Show
            ):
                self._scheduled = True
                QtCore.QTimer.singleShot(STARTUP_DELAY_MS, self, self._start)
                self._window.removeEventFilter(self)  # scheduled: no more events needed
            return False

        def _start(self):
            self.check(updates.PROVIDERS, force=False)

        def request_check(self, provider):
            """A CLI reported it needs an update: check it now, ignoring the 24 h throttle."""
            provider = _ALIASES.get(provider, provider)
            if provider not in updates.SOURCES or provider in self._updating:
                return
            self._retry_deferred()
            with self._claim_lock:
                # At most one forced check per provider and run, and never beside
                # another check of the same provider; a skipped call may retry.
                if provider in self._forced or provider in self._inflight:
                    return
                self._forced.add(provider)
            if not self.check((provider,), force=True):
                with self._claim_lock:
                    self._forced.discard(provider)  # nothing ran: allow a retry

        def _environment_for(self, provider):
            """The window's per-provider check environment.

            ``{}`` when the window has no such hook. ``None`` when the hook
            fails: the environment is then unknown and every caller must skip
            its action rather than run with a guessed one.
            """
            extra = getattr(self._window, "_provider_check_updates", None)
            if not callable(extra):
                return {}
            try:
                return dict(extra(_GUI_IDS.get(provider, provider)))
            except Exception as exc:
                _LOG.warning("CLI check environment unavailable: %s", type(exc).__name__)
                return None

        def _retry_deferred(self):
            """The next opportunity (a check or a request) re-shows a refused notice."""
            if (
                self._deferred and not self._closing
                and not getattr(self._window, "_load_closed", False)
            ):
                self._deferred.clear()
                self._show_next()

        def retry_deferred(self):
            """A Jury action finished, so a notice refused as busy may be shown again."""
            self._retry_deferred()

        def check(self, providers, *, force):
            window = self._window
            if getattr(window, "_load_closed", False) or self._closing:
                return False
            self._retry_deferred()
            factory = getattr(window, "_cli_setup_factory", None)
            if not callable(factory):
                return False
            jobs = []
            with self._claim_lock:
                free = [p for p in providers if p not in self._inflight]
                self._inflight.update(free)
            for provider in free:
                environment = self._environment_for(provider)
                if environment is None:
                    with self._claim_lock:
                        self._inflight.discard(provider)  # skipped: nothing runs
                    continue
                jobs.append((provider, environment))
            if not jobs:
                return False
            threading.Thread(
                target=self._check_in_background, args=(factory, jobs, force),
                daemon=True, name="cli-update-check",
            ).start()
            return True

        def _state_for_check(self):
            with self._state_lock:
                if self._state is None:
                    self._state = updates.UpdateState(updates.UpdateState.default_path())
                return self._state

        def _check_in_background(self, factory, jobs, force):
            for provider, environment in jobs:
                try:
                    self._check_one(factory, provider, environment, force)
                finally:
                    with self._claim_lock:
                        self._inflight.discard(provider)

        def _track(self, session):
            """Remember a background session so quitting can cancel it; False once closing."""
            with self._claim_lock:
                if not self._closing:
                    self._sessions.add(session)
                    return True
            self._cancel(session)
            return False

        def _untrack(self, session):
            with self._claim_lock:
                self._sessions.discard(session)

        @staticmethod
        def _cancel(session):
            cancel = getattr(session, "cancel", None)
            if callable(cancel):
                try:
                    cancel()
                except Exception:
                    pass

        def _check_one(self, factory, provider, environment, force):
            session = None
            try:
                state = self._state_for_check()
                if not force and not state.due(provider):
                    return
                session = factory(provider, None, environment)
                if not self._track(session):
                    return
                notice = self._checker(
                    provider, session, state, force=force, reader=self._reader,
                )
            except Exception as exc:
                _LOG.debug("CLI update check failed: %s", type(exc).__name__)
                return
            finally:
                if session is not None:
                    self._untrack(session)
            if notice is None:
                return
            try:
                self.found.emit(notice)
            except RuntimeError:
                pass  # the window was destroyed while a request was pending

        # -- the notice -------------------------------------------------
        @QtCore.Slot(object)
        def _deliver(self, notice):
            if getattr(self._window, "_load_closed", False):
                return
            if notice.provider in self._updating:
                return
            if notice.provider in self.pending:
                self._retry_deferred()  # a repeated finding is an opportunity too
                return
            self.pending[notice.provider] = notice
            self._show_next()

        def _label(self, notice):
            return _format(
                self._text, "cli_update_available",
                "{provider} {installed} → {latest} available",
                provider=_NAMES.get(notice.provider, notice.provider),
                installed=updates.version_text(notice.installed),
                latest=updates.version_text(notice.latest),
            )

        def _box(self, name, icon, message, buttons):
            QtWidgets = self._QtWidgets
            box = QtWidgets.QMessageBox(self._window)
            box.setObjectName(name)
            box.setIcon(icon)
            box.setWindowTitle(self._text.get("cli_update_title", "CLI update"))
            box.setText(message)
            box.setModal(False)
            made = {}
            for key, label, role in buttons:
                made[key] = box.addButton(label, role)
            self._dialogs.append(box)
            box.finished.connect(lambda *_: self._forget(box))
            return box, made

        def _forget(self, box):
            """Drop a finished dialog from the list and free it."""
            try:
                self._dialogs.remove(box)
            except ValueError:
                pass
            try:
                box.deleteLater()
            except RuntimeError:
                pass

        def _show_next(self):
            if self._dialog is not None or not self.pending:
                return
            provider = next(
                (name for name in self.pending if name not in self._deferred), None,
            )
            if provider is None:
                return
            notice = self.pending[provider]
            QtWidgets = self._QtWidgets
            Box = QtWidgets.QMessageBox
            box, buttons = self._box(
                "cliUpdateNotice", Box.Icon.Information, self._label(notice), [
                    ("now", self._text.get("cli_update_now", "Update now"),
                     Box.ButtonRole.AcceptRole),
                    ("later", self._text.get("cli_update_later", "Later"),
                     Box.ButtonRole.RejectRole),
                ],
            )
            box.setEscapeButton(buttons["later"])
            box.setDefaultButton(buttons["later"])
            self._dialog = box
            # The dialog closes itself on any button, so the choice is read once it
            # has finished: only the explicit *Update now* click starts an update;
            # every other way to close the notice (Later, Escape, the title bar)
            # is "Later".
            box.finished.connect(
                lambda *_: self._resolve(provider, box, buttons["now"], buttons["later"])
            )
            box.show()

        def _quitting(self):
            """Whether the application is going down (the window sets its flag late)."""
            closing_down = getattr(self._QtWidgets.QApplication, "closingDown", None)
            return bool(
                getattr(self._window, "_load_closed", False) or self._closing
                or (callable(closing_down) and closing_down())
            )

        def _resolve(self, provider, box, now_button, later_button):
            if box is not self._dialog:
                return
            if self._quitting():
                # The application is quitting: closing the notice is not a choice.
                self._dialog = None
                return
            clicked = box.clickedButton()
            if clicked is now_button:
                self.accept(provider)
            elif clicked is later_button:
                self.snooze(provider)
            else:
                # Closed without a click (Escape, the title bar, or the box being
                # torn down by a quit that the window has not flagged yet): the
                # quit flags are set a moment later, so decide after this turn.
                QtCore.QTimer.singleShot(
                    0, self, lambda: self._snooze_unless_quitting(provider, box),
                )

        def _snooze_unless_quitting(self, provider, box):
            if box is not self._dialog:
                return
            if self._quitting():
                self._dialog = None
                return
            self.snooze(provider)

        def _close_dialog(self):
            box, self._dialog = self._dialog, None
            if box is not None:
                try:
                    box.finished.disconnect()
                except (RuntimeError, TypeError):
                    pass
                try:
                    # A box closed without a click is resolved one turn later, when
                    # its deferred delete may already have run.
                    box.close()
                except RuntimeError:
                    pass
                self._forget(box)

        def snooze(self, provider):
            """Later: hide this version of this provider's update for seven days."""
            notice = self.pending.pop(provider, None)
            if notice is None:
                return
            try:
                # Held in memory even when the file cannot be written, so the
                # notice stays hidden for the rest of this run.
                if not self._state_for_check().snooze(provider, notice.latest):
                    _LOG.warning("CLI update snooze could not be saved.")
            except Exception as exc:
                _LOG.debug("CLI update snooze failed: %s", type(exc).__name__)
            self._close_dialog()
            self._show_next()

        def accept(self, provider):
            """Update now: the only path that starts an update."""
            notice = self.pending.pop(provider, None)
            if notice is None:
                return False
            self._close_dialog()
            started = self._start_update(notice)
            if not started:
                # Keep the notice, but do not reopen the same box at once: the
                # next check or request shows it again.
                self.pending[provider] = notice
                self._deferred.add(provider)
            self._show_next()
            return started

        # -- the update, through the existing wizard ----------------------
        def _chooser(self):
            return getattr(self._window, "_atlante_jury_chooser", None)

        def _forward(self, method, *args):
            callback = getattr(self._chooser(), method, None)
            if callable(callback):
                try:
                    return callback(*args)
                except Exception:
                    return None
            return None

        def _wizard(self, provider, environment):
            wizard = self._wizards.get(provider)
            if wizard is not None:
                return wizard
            from ..cli_setup import CliSetupWizard

            forward = self._forward
            wizard = CliSetupWizard(
                self._window, self._QtCore, self._QtGui, self._QtWidgets, self._text,
                provider=_GUI_IDS.get(provider, provider), updates=environment,
                factory=self._window._cli_setup_factory,
                state_changed=self._on_wizard_state,
                action_started=lambda *a: forward("_on_cli_setup_action_started", *a),
                progress_changed=lambda *a: forward("_on_cli_setup_progress", *a),
                popup_changed=lambda *a: forward("_on_cli_setup_popup_changed", *a),
            )
            self._wizards[provider] = wizard
            return wizard

        def _start_update(self, notice):
            provider = notice.provider
            window = self._window
            if not callable(getattr(window, "_cli_setup_factory", None)):
                return False
            gui_id = _GUI_IDS.get(provider, provider)
            controllers = getattr(window, "_cli_setup_controllers", None)
            existing = controllers.get(gui_id) if isinstance(controllers, dict) else None
            if getattr(existing, "_busy", False):
                return False  # the Jury chooser is already running an action
            environment = self._environment_for(provider)
            if environment is None:
                return False  # the environment is unknown: no update starts
            snapshot = None
            snapshot_of = getattr(self._chooser(), "_cli_status_snapshot", None)
            if callable(snapshot_of):
                snapshot = snapshot_of(gui_id)
            self._updating[provider] = updates.InstalledCli(notice.path, notice.installed)
            started = False
            try:
                wizard = self._wizard(provider, environment)
                started = bool(wizard.start("update", snapshot=snapshot, updates=environment))
            except Exception as exc:
                _LOG.debug("CLI update could not start: %s", type(exc).__name__)
            finally:
                if not started:
                    self._updating.pop(provider, None)
            return started

        def _on_wizard_state(self, provider, action, result, snapshot, model=""):
            self._forward("_on_cli_setup_state_changed", provider, action, result, snapshot, model)
            provider = _ALIASES.get(provider, provider)
            before = self._updating.get(provider)
            if action == "update" and before is not None:
                state = str(result.get("state") or "error") if hasattr(result, "get") else "error"
                # Captured here, on the GUI thread, and with the check's own
                # environment, so the re-read finds the same binary.
                factory = getattr(self._window, "_cli_setup_factory", None)
                environment = self._environment_for(provider)
                # Only an explicit True from the setup service proves that
                # ``<cli> update`` exited 0; anything else is "not completed".
                completed = (
                    hasattr(result, "get") and result.get("update_completed") is True
                )
                threading.Thread(
                    target=self._judge,
                    args=(provider, before, state, factory, environment, completed),
                    daemon=True, name="cli-update-verify",
                ).start()
            elif action == "install":
                self._updating.pop(provider, None)

        def _read_after_update(self, session, before, completed):
            """Re-read ``--version``; after a completed update wait for a late swap.

            With ``release_on_success`` a released helper may still be replacing
            the binary when the update command has exited 0, so a read that is
            not newer is repeated a few times. ``None`` when the app quits.
            """
            after = self._reader(session)
            if completed is not True:
                return after
            for _ in range(VERIFY_RETRIES):
                if after is not None and after.version > before.version:
                    break
                if self._stop.wait(VERIFY_RETRY_SECONDS) or self._closing:
                    return None
                again = self._reader(session)
                # Once the CLI has answered, a later silent read (the swap still
                # in progress) never downgrades that answer to "broken".
                if again is not None or after is None:
                    after = again
            return after

        def _judge(self, provider, before, state, factory, environment, completed=False):
            """Re-read ``--version`` after every update and classify it from the version.

            A failed update can report rate_limited, login_required and more, so
            the reported state alone never proves success. A read that cannot
            complete (a ``ProcessError``) is "unknown": nothing is shown.
            """
            after = None
            session = None
            try:
                if environment is None:
                    verdict = "unknown"  # the check environment is unknown
                else:
                    session = factory(provider, None, environment)
                    if not self._track(session):
                        verdict = "unknown"
                    else:
                        after = self._read_after_update(session, before, completed)
                        if self._closing:
                            verdict, after = "unknown", None
                        else:
                            verdict = updates.classify_update_outcome(
                                before, state, after, completed=completed,
                            )
            except ProcessError as exc:
                _LOG.debug("CLI update verification did not complete: %s", type(exc).__name__)
                verdict, after = "unknown", None
            except Exception as exc:
                # An internal fault proves nothing about the CLI: never offer a
                # reinstall for it, but leave a trace.
                _LOG.warning("CLI update verification failed: %s", type(exc).__name__)
                verdict, after = "unknown", None
            finally:
                if session is not None:
                    self._untrack(session)
            try:
                self.outcome.emit(provider, verdict, after)
            except RuntimeError:
                pass

        @QtCore.Slot(str, str, object)
        def _on_outcome(self, provider, verdict, after):
            self._updating.pop(provider, None)
            if getattr(self._window, "_load_closed", False) or verdict in ("ok", "unknown"):
                return
            Box = self._QtWidgets.QMessageBox
            name = _NAMES.get(provider, provider)
            if verdict == "kept":
                box, _ = self._box(
                    "cliUpdateFailed", Box.Icon.Warning, _format(
                        self._text, "cli_update_failed_previous_kept",
                        "Update failed — the previous version {version} is still "
                        "installed and working", provider=name,
                        version=updates.version_text(after.version),
                    ), [("close", self._text.get("cli_update_close", "Close"),
                         Box.ButtonRole.AcceptRole)],
                )
            elif verdict == "changed":
                box, _ = self._box(
                    "cliUpdateFailed", Box.Icon.Warning, _format(
                        self._text, "cli_update_failed_changed",
                        "The update reported a problem, but {provider} now answers as "
                        "version {version}.", provider=name,
                        version=updates.version_text(after.version),
                    ), [("close", self._text.get("cli_update_close", "Close"),
                         Box.ButtonRole.AcceptRole)],
                )
            else:
                box, buttons = self._box(
                    "cliUpdateBroken", Box.Icon.Critical, _format(
                        self._text, "cli_update_failed_reinstall",
                        "Update failed and {provider} no longer starts. Reinstall it "
                        "from the official source.", provider=name,
                    ), [
                        ("reinstall", self._text.get("cli_update_reinstall", "Reinstall"),
                         Box.ButtonRole.AcceptRole),
                        ("close", self._text.get("cli_update_close", "Close"),
                         Box.ButtonRole.RejectRole),
                    ],
                )
                buttons["reinstall"].clicked.connect(lambda *_: self.reinstall(provider))
            box.show()

        def reinstall(self, provider):
            """Guided reinstall: the wizard's install action, started by this click."""
            environment = self._environment_for(provider)
            if environment is None:
                # The environment is unknown: nothing is started, and the log says why.
                _LOG.warning("CLI reinstall not started: the provider environment is unavailable.")
                return False
            wizard = self._wizard(provider, environment)
            return wizard.start("install", updates=environment)

        def shutdown(self, *_args):
            """Quit or window destroy: cancel background reads and every wizard."""
            with self._claim_lock:
                self._closing = True
                sessions = list(self._sessions)
            self._stop.set()
            for session in sessions:
                self._cancel(session)
            for wizard in self._wizards.values():
                try:
                    wizard.shutdown()
                except Exception:
                    pass

    return CliUpdateNotifier


def install_cli_update_notifier(window, QtCore, QtGui, QtWidgets, text, **kwargs):
    """Arm the per-launch CLI version check; the notifier owns every notice."""
    return _notifier_class(QtCore)(window, QtGui, QtWidgets, text, **kwargs)
