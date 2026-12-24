"""A settings write that reports how it ended instead of raising.

A write can raise :class:`OSError` (unwritable disk, permission denied) or
:class:`ValueError` (malformed ``vox.md``, rejected value). Its caller answers a
client, so every fault becomes a reason in the reply, never an exception.

A write can land and still leave something for the user to fix (see
:class:`~punt_vox.core.seed_notices.SeedNotices`).  :class:`Written` carries
those notices beside the outcome; the caller passes them on and decides nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_text import ConfigEncodingError
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.tracked_paths import TrackedSpellingError
from punt_vox.core.types.errors import ConfigValueError

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["Written"]

logger = logging.getLogger(__name__)


@final
@dataclass(frozen=True, slots=True)
class Written:
    """How one guarded config write ended."""

    # Why the write failed; None when it landed, which is the contract.
    error: str | None
    notices: tuple[str, ...] = ()

    @classmethod
    def attempted(cls, action: Callable[[], None]) -> Self:
        """Run the write *action*, keeping any notice it raised beside its outcome."""
        with SeedNotices.collected() as notices:
            fault = cls._fault(action)
        return cls(fault, tuple(notices))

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
        except (ConfigValueError, TrackedSpellingError) as exc:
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
