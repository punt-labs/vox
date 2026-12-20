"""Provider API key management for the vox daemon.

The daemon runs as a launchd/systemd service with a stripped environment --
no API keys. This module owns the format of ``~/.punt-labs/vox/keys.env``, a
simple ``KEY=VALUE`` file written at ``vox daemon install`` time from the
caller's environment and loaded at daemon startup before any provider is
instantiated. Both sides read it through :func:`parse_keys_env`.

The set of variable names ``vox daemon install`` snapshots into ``keys.env``
comes from :data:`punt_vox.core.provider_credentials.PROVIDER_KEY_NAMES`, which
in turn is derived from the same :class:`ProviderCredentials` dispatch that
answers the readiness gate. One source of truth, so the write side cannot
save a variable the gate does not read (or omit one it does).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.provider_credentials import (
    PROVIDER_KEY_NAMES,
    SEARCH_KEY_NAME,
    ProviderCredentials,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = [
    "HEADER_CARRIED_KEY_NAMES",
    "PROVIDER_KEY_NAMES",
    "parse_keys_env",
]

# The ``keys.env`` names held to the HTTP-header character set on write.
HEADER_CARRIED_KEY_NAMES: frozenset[str] = (
    ProviderCredentials().header_carried_env_vars() | {SEARCH_KEY_NAME}
)


def parse_keys_env(text: str) -> dict[str, str]:
    """Return the ``KEY=VALUE`` pairs in *text*, each side stripped.

    Blank lines, ``#`` comments, lines with no ``=``, and lines with an empty
    key are skipped; a later line for the same key wins.
    """
    return dict(_assignments(text))


def _assignments(text: str) -> Iterator[tuple[str, str]]:
    """Yield each ``KEY=VALUE`` line of *text* as a stripped pair, in order."""
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and (key := key.strip()) and not key.startswith("#"):
            yield key, value.strip()
