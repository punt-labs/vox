"""Resolve the ``voxd`` endpoint overrides from the environment.

``VOXD_HOST`` / ``VOXD_PORT`` / ``VOXD_TOKEN`` let a caller point the client at a
non-default daemon (a test harness, a remote host). :class:`DaemonEnv` is the one
place that env-var policy lives, so :class:`~punt_vox.client.vox_client.VoxClient`
and its sync facade read an override the same way. An invalid ``VOXD_PORT`` is
refused, never replaced by the local ``serve.port``: the operator named a daemon,
and the local file says nothing about it. Run-file resolution (``serve.port`` /
``serve.token``) lives in :mod:`punt_vox.client.endpoint`.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Self, final

from punt_vox.client.port import PortText

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["DaemonEnv"]


@final
class DaemonEnv:
    """The ``VOXD_*`` endpoint overrides, read once from one environment.

    An instance is a snapshot: :meth:`read` takes the process environment at
    the moment of the call, so a caller that must see a variable set later
    (each connect) reads a fresh one rather than holding an old instance.
    """

    __slots__ = ("_values",)

    _NAMES = ("VOXD_HOST", "VOXD_PORT", "VOXD_TOKEN")

    _values: dict[str, str]  # each name -> its stripped value; "" when unset

    def __new__(cls, environ: Mapping[str, str]) -> Self:
        """Take the stripped ``VOXD_*`` values from *environ*."""
        self = super().__new__(cls)
        self._values = {name: environ.get(name, "").strip() for name in cls._NAMES}
        return self

    @classmethod
    def read(cls) -> Self:
        """Return the overrides the process environment holds now."""
        return cls(os.environ)

    def host(self) -> str:
        """Return ``VOXD_HOST`` or the loopback default."""
        return self._values["VOXD_HOST"] or "127.0.0.1"

    def names_host(self) -> bool:
        """Return True when ``VOXD_HOST`` names the daemon's host."""
        return bool(self._values["VOXD_HOST"])

    def port(self) -> int | None:
        """Return ``VOXD_PORT`` as an int, or ``None`` when it is unset.

        ``None`` is the documented "no override" contract. A value that is not
        an integer in 1-65535 raises ``ValueError`` naming it.

        Raises:
            ValueError: If VOXD_PORT is not a decimal port from 1 through 65535.
        """
        if not (raw := self._values["VOXD_PORT"]):
            return None
        try:
            return PortText(raw).number()
        except ValueError as exc:
            raise ValueError(f"VOXD_PORT={exc}") from None

    def token(self) -> str | None:
        """Return ``VOXD_TOKEN``, or ``None`` to fall back to the token file."""
        return self._values["VOXD_TOKEN"] or None
