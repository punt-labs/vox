"""The one writer of a repo's notify level, speak mode and vibe."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core import dirs
from punt_vox.core.config import ConfigStore
from punt_vox.core.config_writer import Written
from punt_vox.core.types.session_settings import SettingsReply
from punt_vox.core.types.vibe_nudge import NudgeReply
from punt_vox.core.vibe_cadence import VibeCadence

if TYPE_CHECKING:
    from punt_vox.core.types.session_settings import SettingsRequest
    from punt_vox.core.types.vibe_nudge import NudgeRequest

__all__ = ["SessionSettings"]


@final
class SessionSettings:
    """Apply one request at a time to the settings files of the repo it names.

    The daemon alone writes these fields, and each request writes only the
    setting it names: a notify change never touches the speak mode, so a mute the
    user chose, or one inherited from another layer, stays until the user
    changes it.

    A settings file that cannot be read, or a value the files cannot hold, is a
    reply carrying the cause, with nothing written. Anything else that goes
    wrong is the daemon's fault and propagates.

    One lock covers both operations: counting a prompt reads the count and then
    writes it, so without the lock two prompts could count as one, and a count
    could overwrite the zero a mode change had just written.
    """

    __slots__ = ("_cadence", "_lock")

    _cadence: VibeCadence
    _lock: threading.Lock

    def __new__(cls, cadence: VibeCadence | None = None) -> Self:
        """Create the writer; *cadence* defaults to the standard reminder pace."""
        self = super().__new__(cls)
        self._cadence = cadence if cadence is not None else VibeCadence()
        self._lock = threading.Lock()
        return self

    def apply(self, request: SettingsRequest) -> SettingsReply:
        """Write the one setting *request* names, and say what landed."""
        root = Path(request.root)
        updates = request.change()

        def write() -> None:
            # Read first: a refused change must not seed the repo's config.
            ConfigStore.refuse_unreadable(dirs.find_config_dir(root))
            ConfigStore(dirs.writable_config_dir(root), start=root).write_fields(
                updates
            )

        with self._lock:
            written = Written.attempted(write)
        warning = "; ".join(written.notices) or None
        if written.error is not None:
            return SettingsReply(error=written.error, warning=warning)
        return SettingsReply(
            notify=request.notify,
            speak=request.speak,
            vibe=request.vibe,
            warning=warning,
        )

    def nudge(self, request: NudgeRequest) -> NudgeReply:
        """Count one prompt, or start over, and say whether a reminder is due."""
        root = Path(request.root)
        with self._lock:
            found = ConfigStore.hook_dir(root)
            source = found or dirs.resolve_config_dir(root)
            held = ConfigStore(source, start=root).read()
            # A broken file reads as empty: a count written from that would
            # replace the file with the count alone.
            refused = Written.attempted(lambda: ConfigStore.refuse_unreadable(found))
            if refused.error is not None:
                turns = held.vibe_nudge_turns
                return NudgeReply(held.vibe_mode, turns, turns, error=refused.error)
            step = self._cadence.advance(held, reset=request.reset)
            return self._saved(step, found, root)

    @staticmethod
    def _saved(step: NudgeReply, found: Path | None, root: Path) -> NudgeReply:
        """Write the count *step* reached, and return what then holds.

        *found* is the config directory the repo reads; None when it has none.
        A count that cannot be saved stays where it was with no reminder due:
        otherwise every later prompt would be due one too.
        """
        if step.turns == step.before:
            return step
        written = Written.attempted(
            lambda: ConfigStore.counter_dir(found, root).write_fields(
                {"vibe_nudge_turns": str(step.turns)}
            )
        )
        if written.error is None:
            return step
        return replace(step, turns=step.before, due=False, error=written.error)
