"""The one writer of a repo's settings and of what each session holds."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_writer import Written
from punt_vox.core.types.session_settings import SettingsReply
from punt_vox.core.types.vibe_nudge import NudgeReply
from punt_vox.core.vibe_cadence import VibeCadence
from punt_vox.daemon.session_settings.repo_settings import RepoSettings
from punt_vox.daemon.session_settings.sessions import SessionStore

if TYPE_CHECKING:
    from punt_vox.core.types.session_settings import SettingsRequest
    from punt_vox.core.types.session_view import SessionView, ViewRequest
    from punt_vox.core.types.vibe_nudge import NudgeRequest

__all__ = ["SessionSettings"]


@final
class SessionSettings:
    """Read and write what a repo and each session in it go by, one at a time.

    The daemon alone writes these fields, and each request writes only the
    setting it names: a notify change never touches the speak mode, so a mute the
    user chose, or one inherited from another layer, stays until the user
    changes it.

    A settings file that cannot be read, or a value the files cannot hold, is a
    reply carrying the cause, with nothing written. Anything else that goes
    wrong is the daemon's fault and propagates.

    One lock covers every operation: counting a prompt reads the count and then
    writes it, so without the lock two prompts could count as one.
    """

    __slots__ = ("_cadence", "_lock", "_sessions")

    _cadence: VibeCadence
    _lock: threading.Lock
    _sessions: SessionStore

    def __new__(
        cls,
        cadence: VibeCadence | None = None,  # None: the standard reminder pace.
        sessions: SessionStore | None = None,  # None: this machine's own store.
    ) -> Self:
        """Create the writer over *sessions*, reminding at the pace of *cadence*."""
        self = super().__new__(cls)
        self._cadence = cadence if cadence is not None else VibeCadence()
        self._lock = threading.Lock()
        self._sessions = sessions if sessions is not None else SessionStore.installed()
        return self

    def view(self, request: ViewRequest) -> SessionView:
        """Return the settings in force where *request* asks from.

        A file that cannot be read is named in the view, and what it would have
        said falls back: a session's own vibe to the repo's, a setting to its
        default.
        """
        with self._lock:
            default = RepoSettings(Path(request.root)).view()
            if request.session is None:
                return default
            return self._sessions.seen(request.session, default)

    def apply(self, request: SettingsRequest) -> SettingsReply:
        """Write the one setting *request* names, and say what landed.

        A vibe chosen in a session is that session's own; anything else is the
        repo's, and so the default of every session that chose no vibe.
        """
        with self._lock:
            written = Written.attempted(lambda: self._write(request, self._sessions))
        warning = "; ".join(written.notices) or None
        if written.error is not None:
            return SettingsReply(error=written.error, warning=warning)
        return SettingsReply(
            notify=request.notify,
            speak=request.speak,
            vibe=request.vibe,
            warning=warning,
        )

    @staticmethod
    def _write(request: SettingsRequest, sessions: SessionStore) -> None:
        """Write *request* where it belongs: the repo's files, or *sessions*."""
        repo = RepoSettings(Path(request.root))
        if request.session is None or request.vibe is None:
            repo.write(request.change())
        else:
            record = sessions.get(request.session)
            sessions.put(request.session, record.choosing(request.vibe, repo))

    def nudge(self, request: NudgeRequest) -> NudgeReply:
        """Count one prompt of a session, or start its count over.

        A count that cannot be read or saved stays where it was with no reminder
        due: otherwise every later prompt would be due one too. A settings file
        that cannot be read is refused as well, because what it holds decides
        whether the prompt counts.
        """
        steps: list[NudgeReply] = []

        def count() -> None:
            repo = RepoSettings(Path(request.root))
            repo.refuse_unreadable()
            record = self._sessions.get(request.session)
            step = self._cadence.advance(
                record.seen(repo.view()), record.turns, reset=request.reset
            )
            steps.append(step)
            self._sessions.count(request.session, record, step.turns)

        with self._lock:
            written = Written.attempted(count)
        step = steps[0] if steps else NudgeReply(mode="", before=0, turns=0)
        if written.error is None:
            return step
        return replace(step, turns=step.before, due=False, error=written.error)
