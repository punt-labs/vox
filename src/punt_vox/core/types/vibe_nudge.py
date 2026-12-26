"""The values a ``vibe_nudge`` exchange carries: a request and its reply."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.hook_session_id import require_session_id
from punt_vox.core.types.repo_root import RepoRoot

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["NudgeReply", "NudgeRequest"]


@final
@dataclass(frozen=True, slots=True)
class NudgeRequest:
    """Count one prompt of a session toward its vibe reminder, or start over.

    Counting is not idempotent: a request sent twice counts two prompts, so a
    client sends each one once and never retries it. The repo is the absolute
    directory the session works in, at or below the repo's root.

    Raises:
        ValueError: If the repo is not an absolute path, or the session id is
            blank or over-long.
    """

    repo: str
    session: str
    reset: bool = False

    def __post_init__(self) -> None:
        RepoRoot(self.repo)
        require_session_id(self.session, "vibe_nudge")

    @property
    def root(self) -> str:
        """Return the directory with no trailing slash and no ``.`` segments."""
        return RepoRoot(self.repo).normalized

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a request frame; a missing or mistyped field raises ``ValueError``."""
        return cls(
            repo=frame.require_str("repo"),
            session=frame.require_str("session"),
            reset=frame.require_bool("reset"),
        )

    def fields(self) -> dict[str, object]:
        """Return the request's fields."""
        return {"repo": self.root, "session": self.session, "reset": self.reset}


@final
@dataclass(frozen=True, slots=True)
class NudgeReply:
    """Where the count stood, where it stands now, and whether a reminder is due."""

    mode: str
    before: int
    turns: int
    due: bool = False
    # Why the count was not saved; None when it was, which is the contract.
    error: str | None = None

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a reply frame; a missing or mistyped field raises ``ValueError``."""
        return cls(
            mode=frame.require_str("mode"),
            before=frame.require_int("before"),
            turns=frame.require_int("turns"),
            due=frame.require_bool("due"),
            error=frame.opt_str("error"),
        )

    def to_wire(self) -> dict[str, object]:
        """Return the reply frame body, without its id."""
        body: dict[str, object] = {
            "type": "vibe_nudge",
            "mode": self.mode,
            "before": self.before,
            "turns": self.turns,
            "due": self.due,
        }
        return body if self.error is None else {**body, "error": self.error}
