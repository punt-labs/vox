"""Guarded refresh+write for the switch tools' config-side operations.

The MCP switch tools (``mic:model``, ``mic:provider``, ``mic:voice``) all
share the same config-side dependency: read the current values
(``session.refresh_from_config()``) and, when the caller named a value,
persist it (``ConfigStore(...).write_field(...)``). Both calls can raise
:class:`OSError` (unwritable disk, permission denied) or :class:`ValueError`
(malformed ``vox.md``, rejected value). The switch tools' contract is that
they *never* raise across their MCP boundary -- every fault becomes a JSON
``{"error": ...}`` envelope -- so the config calls need the same guarding
on every tool.

Holding the guard here (rather than duplicating three try/except pairs in
``server_switches.py``) means the invariant lives in one place; each switch
tool composes a :class:`ConfigWriter` at construction and calls
``self._config.refresh(...)`` and a guarded write on its
config-side paths.

A write can land and still leave something for the user to fix (see
:class:`~punt_vox.seed_notices.SeedNotices`).  Each write returns a
:class:`Written`, which carries those notices into the tool's reply as a
``warning`` field; the tool passes them through and decides nothing.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.config import ConfigStore
from punt_vox.seed_notices import SeedNotices

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.server import SessionConfig

    type _ConfigCheck = Callable[[dict[str, str]], None]

__all__ = ["ConfigWriter", "Written"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True, slots=True)
class Written:
    """How one guarded config write ended."""

    # The JSON error envelope; None when the write landed, which is the contract.
    error: str | None
    notices: tuple[str, ...] = ()

    def reply(self, payload: dict[str, object]) -> str:
        """Return the JSON reply for a write that landed: *payload* and any warning."""
        if self.notices:
            payload = payload | {"warning": "; ".join(self.notices)}
        return json.dumps(payload)


@final
class ConfigWriter:
    """Refresh a session or persist a field; return an error envelope on I/O faults."""

    __slots__ = ("_config_dir_finder",)
    _config_dir_finder: Callable[[], Path | None]

    def __new__(cls, config_dir_finder: Callable[[], Path | None]) -> Self:
        """Create a config writer."""
        self = super().__new__(cls)
        self._config_dir_finder = config_dir_finder
        return self

    def refresh(self, session: SessionConfig) -> str | None:
        """Refresh *session* from disk; return an error envelope, or None on success."""
        return self._guarded(session.refresh_from_config)

    def write_voice(self, voice: str, check: _ConfigCheck) -> Written:
        """Persist *voice* after checking the current config under the write lock."""
        return self._written(
            lambda: self._store().write_field("voice", voice, check=check)
        )

    def write_fields(self, updates: dict[str, str]) -> Written:
        """Persist *updates* in one write and say how it ended."""
        return self._written(lambda: self._store().write_fields(updates))

    def _written(self, action: Callable[[], None]) -> Written:
        """Run the write *action*, keeping any notice it raised beside its outcome."""
        with SeedNotices.collected() as notices:
            error = self._guarded(action)
        return Written(error, tuple(notices))

    def _store(self) -> ConfigStore:
        return ConfigStore(self._config_dir_finder())

    @staticmethod
    def _guarded(action: Callable[[], None]) -> str | None:
        """Run *action*, funnelling filesystem/config faults to a JSON envelope."""
        try:
            action()
        except (OSError, ValueError) as exc:
            logger.exception("Config I/O failed")
            return json.dumps({"error": str(exc)})
        return None
