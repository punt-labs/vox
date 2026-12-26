"""The values a ``session_view`` exchange carries: what a session goes by."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.hook_session_id import require_session_id
from punt_vox.core.types.repo_root import RepoRoot
from punt_vox.core.vibe_state import VibeState

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["SessionView", "ViewRequest"]


@final
@dataclass(frozen=True, slots=True)
class ViewRequest:
    """Ask what a session, or a plain shell, working in a directory goes by.

    Raises:
        ValueError: If the repo is not an absolute path, or the session id is
            blank or over-long.
    """

    repo: str  # The absolute directory the asker works in.
    session: str | None = None  # None: a plain shell, which sees the repo's own.

    def __post_init__(self) -> None:
        RepoRoot(self.repo)
        if self.session is not None:
            require_session_id(self.session, "session_view")

    @property
    def root(self) -> str:
        """Return the directory with no trailing slash and no ``.`` segments."""
        return RepoRoot(self.repo).normalized

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a request frame; a missing or mistyped field raises ``ValueError``."""
        return cls(repo=frame.require_str("repo"), session=frame.opt_str("session"))

    def fields(self) -> dict[str, object]:
        """Return the request's fields, naming a session only when there is one."""
        named = {} if self.session is None else {"session": self.session}
        return {"repo": self.root, **named}


@final
@dataclass(frozen=True, slots=True)
class SessionView:
    """The notify level, speak mode and vibe in force, read by voxd.

    The vibe is the session's own once it has chosen one, else the repo's.
    """

    notify: str = "n"  # "y" | "c" | "n"
    speak: str = "y"  # "y" | "n"
    vibe: VibeState = field(default_factory=VibeState)
    # The repo the settings belong to; None when they are the user's global ones.
    repo_name: str | None = None
    # Whether the directory has vox settings or is in an enabled repo. When it
    # has neither, a hook fired there stays silent.
    configured: bool = True
    # The file passed over because it could not be read; None when all were read.
    unreadable: str | None = None

    @property
    def heeds_reminders(self) -> bool:
        """Return whether a reminder to look at the mood could matter here.

        The user owns the vibe in ``manual`` and there is none in ``off``. The
        mood only colours synthesized speech, so with notifications or speech
        off nobody would hear it. A directory with no vox settings is silent.
        """
        audible = self.configured and "n" not in (self.notify, self.speak)
        return audible and self.vibe.mode == "auto"

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a reply frame; a missing or mistyped field raises ``ValueError``."""
        return cls(
            notify=frame.require_str("notify"),
            speak=frame.require_str("speak"),
            vibe=VibeState.from_wire(frame.require_object("vibe")),
            repo_name=frame.opt_str("repo_name"),
            configured=frame.require_bool("configured"),
            unreadable=frame.opt_str("unreadable"),
        )

    def to_wire(self) -> dict[str, object]:
        """Return the reply frame body, without its id."""
        body: dict[str, object] = {
            "type": "session_view",
            "notify": self.notify,
            "speak": self.speak,
            "vibe": self.vibe.to_wire(),
            "configured": self.configured,
        }
        named = (("repo_name", self.repo_name), ("unreadable", self.unreadable))
        body.update({name: value for name, value in named if value is not None})
        return body

    @staticmethod
    def unknown_fields() -> dict[str, object]:
        """Return what a status reading shows when voxd cannot be asked."""
        unknown = dict.fromkeys(("notify", "speak", "vibe_mode"), "unknown")
        return {**unknown, "vibe": None, "vibe_tags": None}

    def fields(self) -> dict[str, object]:
        """Return the settings under the names a status reading shows them by.

        A settings file passed over is named, so defaults never pass for choices.
        """
        shown = {"notify": self.notify, "speak": self.speak, **self.vibe.fields()}
        if self.unreadable is not None:
            shown["settings_unreadable"] = self.unreadable
        return shown
