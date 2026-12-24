"""The values a ``session_settings`` exchange carries: a request and its reply."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.errors import ConfigValueError

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["InvalidSettingsRequestError", "SettingsReply", "SettingsRequest"]

_NOTIFY_LEVELS = frozenset({"n", "y", "c"})
_SPEAK_MODES = frozenset({"y", "n"})


class InvalidSettingsRequestError(ValueError):
    """A ``session_settings`` request the client built wrongly: its rejection."""


@final
@dataclass(frozen=True, slots=True)
class SettingsRequest:
    """One notify level or one speak mode, for the repo the request comes from.

    Notify is ``y`` (task completion and permission prompts) or ``c``
    (continuous, which also announces real-time signals); off is not a level,
    it is the enablement marker's. Speak is ``y`` (voice) or ``n`` (chimes
    only). A request names exactly one of them. The repo is the absolute root
    of the repo whose ``vox.local.md`` the daemon writes.

    Raises:
        InvalidSettingsRequestError: If the request does not name exactly one
            setting, a value the setting cannot hold, or a repo that is not an
            absolute path.
    """

    repo: str
    notify: str | None = None  # None: the request does not name a notify level.
    speak: str | None = None  # None: the request does not name a speak mode.

    def __post_init__(self) -> None:
        if (self.notify is None) == (self.speak is None):
            msg = "session_settings takes exactly one of notify and speak"
            raise InvalidSettingsRequestError(msg)
        if self.notify is not None and self.notify not in _NOTIFY_LEVELS:
            msg = f"invalid notify level {self.notify!r}: use n, y or c"
            raise InvalidSettingsRequestError(msg)
        if self.speak is not None and self.speak not in _SPEAK_MODES:
            msg = f"invalid speak mode {self.speak!r}: use y or n"
            raise InvalidSettingsRequestError(msg)
        if not self.repo.startswith("/"):
            msg = f"repo must be an absolute path: {self.repo!r}"
            raise InvalidSettingsRequestError(msg)

    @property
    def root(self) -> str:
        """Return the repo's normalized root: no trailing slash, no ``.`` segments."""
        # normpath keeps a leading "//" as is, so the slashes are collapsed first.
        return posixpath.normpath(f"/{self.repo.lstrip('/')}")

    def change(self) -> dict[str, str]:
        """Return the one setting the request names, by field name."""
        if self.notify is not None:
            return {"notify": self.notify}
        if self.speak is not None:
            return {"speak": self.speak}
        return {}  # unreachable: the request names exactly one setting

    def fields(self) -> dict[str, object]:
        """Return the request's fields: the repo and the one setting it names."""
        return {"repo": self.root, **self.change()}

    def to_wire(self) -> dict[str, object]:
        """Return the request frame body, without its id."""
        return {"type": "session_settings", **self.fields()}


@final
@dataclass(frozen=True, slots=True)
class SettingsReply:
    """What a ``session_settings`` request changed, or why it changed nothing.

    A refusal (a settings file that cannot be read, a value the files cannot
    hold) is a reply carrying an ``error``, not an exception: nothing was
    written. A notice the write raised rides along as ``warning``, whether or
    not the write landed.
    """

    # The notify level written; None when the request did not name one.
    notify: str | None = None
    # The speak mode written. A notify change that turned speech on carries it.
    speak: str | None = None
    # Why nothing was written; None when the write landed, which is the contract.
    error: str | None = None
    # A notice the write raised; None when it raised none.
    warning: str | None = None

    def checked(self) -> Self:
        """Return this reply when the write landed; raise its refusal when not.

        Raises:
            ConfigValueError: If the reply carries an ``error``.
        """
        if self.error is not None:
            raise ConfigValueError(self.error)
        return self

    def written(self) -> dict[str, str]:
        """Return the fields the daemon wrote, by name."""
        fields = (("notify", self.notify), ("speak", self.speak))
        return {name: value for name, value in fields if value is not None}

    def to_wire(self) -> dict[str, object]:
        """Return the reply frame body, without its id."""
        body: dict[str, object] = {"type": "session_settings"}
        fields = (
            ("notify", self.notify),
            ("speak", self.speak),
            ("error", self.error),
            ("warning", self.warning),
        )
        body.update({name: value for name, value in fields if value is not None})
        return body

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a reply frame; a field of the wrong type raises ``ValueError``."""
        return cls(
            notify=frame.opt_str("notify"),
            speak=frame.opt_str("speak"),
            error=frame.opt_str("error"),
            warning=frame.opt_str("warning"),
        )
