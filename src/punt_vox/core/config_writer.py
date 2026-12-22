"""Guarded refresh+write for the switch tools' config-side operations.

The MCP switch tools (``mic:model``, ``mic:provider``, ``mic:voice``) all
share the same config-side dependency: read the current values
(``session.refresh_from_config()``) and, when the caller named a value,
persist it (``ConfigStore(...).write_fields(...)``). Both calls can raise
:class:`OSError` (unwritable disk, permission denied) or :class:`ValueError`
(malformed ``vox.md``, rejected value). The switch tools' contract is that
they *never* raise across their MCP boundary -- every fault becomes a JSON
``{"error": ...}`` envelope -- so the config calls need the same guarding
on every tool.

Holding the guard here (rather than duplicating three try/except pairs in
``mcp/switches.py``) means the invariant lives in one place; each switch
tool composes a :class:`ConfigWriter` at construction and calls
``self._config.refresh(...)`` and a guarded write on its
config-side paths.

A write can land and still leave something for the user to fix (see
:class:`~punt_vox.core.seed_notices.SeedNotices`).  Each write returns a
:class:`Written`, which carries those notices into the tool's reply as a
``warning`` field; the tool passes them through and decides nothing.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, Self, final

from punt_vox.core.config import ConfigStore
from punt_vox.core.config_text import ConfigEncodingError
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.types.errors import ConfigValueError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    type _ConfigCheck = Callable[[dict[str, str]], None]

__all__ = ["ConfigWriter", "Written"]

logger = logging.getLogger(__name__)


class _RefreshableSession(Protocol):
    """A session that can re-read its settings from disk."""

    def refresh_from_config(self, *, strict: bool = False) -> str | None:
        """Re-read the config files; a strict read raises for an unreadable one."""
        ...


@final
@dataclass(frozen=True, slots=True)
class Written:
    """How one guarded config write ended."""

    # Why the write failed; None when it landed, which is the contract.
    error: str | None
    notices: tuple[str, ...] = ()

    def reply(self, payload: dict[str, object]) -> str:
        """Return the JSON reply: *payload*, or the error envelope if the write failed.

        Either way a notice the write raised rides along as ``warning``: what
        it reports is true whether or not the write that found it landed.
        """
        body = payload if self.error is None else {"error": self.error}
        if self.notices:
            body = body | {"warning": "; ".join(self.notices)}
        return json.dumps(body)


@final
class ConfigWriter:
    """Refresh a session or persist a field; return an error envelope on I/O faults."""

    __slots__ = ("_config_dir_finder",)
    _config_dir_finder: Callable[[], Path]

    def __new__(cls, config_dir_finder: Callable[[], Path]) -> Self:
        """Create a config writer."""
        self = super().__new__(cls)
        self._config_dir_finder = config_dir_finder
        return self

    @staticmethod
    def refresh(session: _RefreshableSession) -> str | None:
        """Refresh *session* from disk; return an error envelope, or None on success.

        The read is strict: a tool acts on what it reads, so a settings file
        that cannot be read is an error naming it, never the defaults.
        """

        def read_strictly() -> None:
            session.refresh_from_config(strict=True)

        fault = ConfigWriter._fault(read_strictly)
        return None if fault is None else json.dumps({"error": fault})

    def write_voice(self, voice: str, check: _ConfigCheck) -> Written:
        """Persist *voice* after checking the current config under the write lock.

        The config directory is looked up inside the guarded write, at each
        write: a lookup that fails is reported like any other write fault.
        """
        find = self._config_dir_finder
        return self._written(
            lambda: ConfigStore(find()).write_fields({"voice": voice}, check=check)
        )

    def write_fields(self, updates: dict[str, str]) -> Written:
        """Persist *updates* in one write and say how it ended."""
        find = self._config_dir_finder
        return self._written(lambda: ConfigStore(find()).write_fields(updates))

    @staticmethod
    def _written(action: Callable[[], None]) -> Written:
        """Run the write *action*, keeping any notice it raised beside its outcome."""
        with SeedNotices.collected() as notices:
            fault = ConfigWriter._fault(action)
        return Written(fault, tuple(notices))

    @staticmethod
    def _fault(action: Callable[[], None]) -> str | None:
        """Run *action* and return why it failed, or None when it did not.

        A value the caller sent that cannot be stored is a refusal, logged as
        one line, and so is a settings file that cannot be read: the user's own
        file is at fault, so the reply names it and the log has no traceback.
        Everything else is a fault and keeps its traceback: a filesystem error
        or any other ``ValueError`` raised beneath the action.
        """
        try:
            action()
        except ConfigValueError as exc:
            logger.warning("Config change refused: %s", exc)
            return str(exc)
        except (ConfigEncodingError, ConfigUnreadableError) as exc:
            # The user's own file is at fault, not the code: no traceback.
            logger.warning("Settings file unreadable: %s", exc.summary)
            return exc.summary
        except (OSError, ValueError) as exc:
            logger.exception("Config I/O failed")
            return str(exc)
        return None
