"""What one Claude Code session holds in voxd."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.core.vibe_state import VibeState

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject
    from punt_vox.core.types.session_view import SessionView
    from punt_vox.core.vibe import VibeChange
    from punt_vox.daemon.session_settings.repo_settings import RepoSettings

__all__ = ["RETENTION_SECONDS", "SessionRecord"]

# A session can be resumed days later, so what it holds outlives its end.
RETENTION_SECONDS: Final = 30 * 24 * 60 * 60

_RENEW_SECONDS: Final = 24 * 60 * 60


@final
@dataclass(frozen=True, slots=True)
class SessionRecord:
    """One session's prompts since its last vibe reminder, and the vibe it chose."""

    turns: int = 0
    vibe: VibeState | None = None  # None: the session follows its repo's vibe.
    used: int = 0  # When the record was last written, in seconds since the epoch.

    @classmethod
    def from_record(cls, record: JsonObject) -> Self:
        """Read a stored record; a missing or mistyped field raises ``ValueError``."""
        vibe = record.opt_object("vibe")
        return cls(
            turns=record.require_int("turns"),
            vibe=None if vibe is None else VibeState.from_wire(vibe),
            used=record.require_int("used"),
        )

    def to_record(self) -> dict[str, object]:
        """Return the record as it is stored."""
        chosen = {} if self.vibe is None else {"vibe": self.vibe.to_wire()}
        return {"turns": self.turns, "used": self.used, **chosen}

    def seen(self, default: SessionView) -> SessionView:
        """Return *default* with the session's own vibe, when it chose one."""
        return default if self.vibe is None else replace(default, vibe=self.vibe)

    def choosing(self, change: VibeChange, repo: RepoSettings) -> SessionRecord:
        """Return the record after *change*, which starts from the vibe seen now.

        Naming a mode starts the count of prompts over.

        Raises:
            ConfigUnreadableError: If the change starts from the vibe of *repo*
                and a settings file there cannot be read.
            ConfigEncodingError: As above, for a file that is not UTF-8.
        """
        if self.vibe is None:
            repo.refuse_unreadable()
        return replace(
            self,
            vibe=(self.vibe or repo.view().vibe).after(change),
            turns=self.turns if change.mode is None else 0,
        )

    @property
    def is_empty(self) -> bool:
        """Return whether the record says no more than a missing one would."""
        return self.turns == 0 and self.vibe is None

    def is_ageing_at(self, now: int) -> bool:
        """Return whether a session in use should redate the record at *now*."""
        return not self.is_empty and now - self.used >= _RENEW_SECONDS

    def is_kept_at(self, now: int) -> bool:
        """Return whether the record is still worth storing at *now*."""
        return not self.is_empty and now - self.used < RETENTION_SECONDS
