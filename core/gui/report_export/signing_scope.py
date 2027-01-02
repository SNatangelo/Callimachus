"""The signing key the desktop app's in-process report checks must use.

Runs are signed by a subprocess that receives the app's effective environment
(the settings file plus keyring secrets). The GUI process's own os.environ lacks
that key, so every in-process verification of a signed report must resolve it
from the same source. The provider is registered once by the desktop entry point
and read again for every scope, so a key changed in Settings applies to the next
open or export without a restart. The key is never written into os.environ.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from core.infra.integrity import signing

_provider: Callable[[], Mapping[str, str]] | None = None


def set_signing_environment_provider(
    provider: Callable[[], Mapping[str, str]] | None,
) -> None:
    global _provider
    _provider = provider


@contextmanager
def desktop_signing_scope() -> Iterator[None]:
    """Resolve signing keys from the app's effective environment in this thread.

    Without a registered provider (CLI, tests) behavior is unchanged. A provider
    that raises propagates, so the check fails closed instead of falling back to
    the process environment.
    """
    if _provider is None:
        yield
        return
    environ = _provider()
    # Only the two signing names enter the scope, never the other secrets the
    # app's environment carries (provider API keys, keyring values).
    names = (signing.ENV_KEY_FILE, signing.ENV_KEY)
    with signing.environment_scope({name: environ[name] for name in names if name in environ}):
        yield
