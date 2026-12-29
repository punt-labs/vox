"""The values a ``session_settings`` exchange carries: a request and its reply."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.hook_session_id import require_session_id
from punt_vox.core.types.errors import ConfigValueError
from punt_vox.core.types.repo_root import RepoRoot
from punt_vox.core.vibe import VibeChange

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

logger = logging.getLogger(__name__)

__all__ = [
    "InvalidSettingsRequestError",
    "NotifyLevel",
    "SettingsReply",
    "SettingsRequest",
    "SpeakMode",
]


class _Choice(StrEnum):
    """A setting's stored codes, each named by the word the user reads."""

    @property
    def label(self) -> str:
        """Return the word for this choice, as every client shows it."""
        return self.name.capitalize()

    @classmethod
    def label_of(cls, code: str) -> str:
        """Return the word for a stored *code*, or *code* when it names no choice."""
        return cls(code).label if code in cls else code

    @classmethod
    def from_word(cls, word: str) -> Self:
        """Return the choice a user names in lower case.

        Raises:
            ValueError: If *word* names no choice; the message lists the words.
        """
        words = {choice.name.lower(): choice for choice in cls}
        if word not in words:
            *others, last = words
            raise ValueError(f"mode must be {', '.join(others)} or {last}")
        return words[word]


@final
class NotifyLevel(_Choice):
    """When Vox notifies: never, at key moments, or for real-time signals too."""

    OFF = "n"
    ON = "y"
    CONTINUOUS = "c"

    @property
    def reply(self) -> str:
        """Return the setting and its value, as a reply to a change says it."""
        return f"Notify: {self.label}"


@final
class SpeakMode(_Choice):
    """Whether a notification is spoken; when it is not, its chime still plays."""

    OFF = "n"
    ON = "y"

    @classmethod
    def accepts(cls, mode: str) -> bool:
        """Reject unsupported modes without recording caller-controlled text."""
        if mode in cls:
            return True
        logger.warning(
            "speak rejected reason=invalid_mode id=%s", uuid.uuid4().hex[:12]
        )
        return False

    @property
    def reply(self) -> str:
        """Return the setting and its value, as a reply to a change says it."""
        chimes = " (chimes still play)" if self is SpeakMode.OFF else ""
        return f"Voice: {self.label}{chimes}"


class InvalidSettingsRequestError(ValueError):
    """A ``session_settings`` request the client built wrongly: its rejection."""


@final
@dataclass(frozen=True, slots=True)
class SettingsRequest:
    """One notify level, speak mode or vibe change, for the repo it comes from.

    Notify is a :class:`NotifyLevel` code: ``n`` (off), ``y`` (task completion
    and permission prompts) or ``c`` (continuous, which also announces
    real-time signals). Off silences notifications and leaves Vox enabled.
    Speak is a :class:`SpeakMode` code: ``y`` (voice) or ``n`` (chimes only).
    A vibe change is a mood, tags and a detection mode, any of which it
    may leave out. A request names exactly one of the three. The repo is
    the absolute directory the change was made from, at or below the repo's
    root: the daemon writes the ``vox.local.md`` a session there reads.

    Raises:
        InvalidSettingsRequestError: If the request does not name exactly one
            setting, names a value the setting cannot hold, a repo that is not
            an absolute path, or a session for anything but a vibe.
    """

    repo: str
    notify: str | None = None  # None: the request does not name a notify level.
    speak: str | None = None  # None: the request does not name a speak mode.
    vibe: VibeChange | None = None  # None: the request does not change the vibe.
    # The session whose vibe changes; None: the repo's, which is the default of
    # every session that chose none. Notify and speak are always the repo's.
    session: str | None = None

    def __post_init__(self) -> None:
        if len(self._named()) != 1:
            msg = "session_settings takes exactly one of notify, speak and vibe"
            raise InvalidSettingsRequestError(msg)
        try:
            self._validate_value()
            RepoRoot(self.repo)
            self._validate_session()
        except ValueError as exc:
            raise InvalidSettingsRequestError(str(exc)) from exc

    def _validate_session(self) -> None:
        """Raise ``ValueError`` when a session is named wrongly or for no vibe."""
        if self.session is None:
            return
        require_session_id(self.session, "session_settings")
        if self.vibe is None:
            msg = f"{self.setting} is set for a repo, not for one session"
            raise ValueError(msg)

    def _validate_value(self) -> None:
        """Raise ``ValueError`` when the setting named cannot hold its value."""
        if self.vibe is not None:
            self.vibe.validate()
        elif self.notify is not None and self.notify not in NotifyLevel:
            msg = f"invalid notify level {self.notify!r}: use n, y or c"
            raise ValueError(msg)
        elif self.speak is not None and self.speak not in SpeakMode:
            msg = f"invalid speak mode {self.speak!r}: use y or n"
            raise ValueError(msg)

    @property
    def root(self) -> str:
        """Return the directory with no trailing slash and no ``.`` segments."""
        return RepoRoot(self.repo).normalized

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a request frame.

        Raises:
            ValueError: If a field has the wrong type, or the request is invalid
                (:class:`InvalidSettingsRequestError`).
        """
        vibe = frame.opt_object("vibe")
        return cls(
            repo=frame.require_str("repo"),
            notify=frame.opt_str("notify"),
            speak=frame.opt_str("speak"),
            vibe=None if vibe is None else VibeChange.from_wire(vibe),
            session=frame.opt_str("session"),
        )

    @property
    def setting(self) -> str:
        """Return the name of the one setting the request changes."""
        return next(iter(self._named()))

    def supersedes(self, older: SettingsRequest) -> bool:
        """Return whether this request overwrites every field *older* writes."""
        same_holder = (self.root, self.session) == (older.root, older.session)
        return same_holder and self.change().keys() >= older.change().keys()

    def change(self) -> dict[str, str]:
        """Return the settings fields the request writes, by field name."""
        if self.vibe is not None:
            return self.vibe.resolve()
        named = (("notify", self.notify), ("speak", self.speak))
        return {name: value for name, value in named if value is not None}

    def fields(self) -> dict[str, object]:
        """Return the request's fields: the repo, any session, and the one setting."""
        holder = {} if self.session is None else {"session": self.session}
        return {"repo": self.root, **holder, **self._named()}

    def _named(self) -> dict[str, object]:
        """Return the settings the request names, by name, as the wire carries them."""
        vibe = None if self.vibe is None else self.vibe.to_wire()
        named = (("notify", self.notify), ("speak", self.speak), ("vibe", vibe))
        return {name: value for name, value in named if value is not None}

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
    # The speak mode written; None when the request did not name one.
    speak: str | None = None
    # The vibe change written; None when the request did not name one.
    vibe: VibeChange | None = None
    # Why nothing was written; None when the write landed, which is the contract.
    error: str | None = None
    # A notice the write raised; None when it raised none.
    warning: str | None = None

    def checked(self) -> Self:
        """Return this reply when the write landed; raise its refusal when not.

        The refusal's text includes any ``warning``: it can be the only report
        that an earlier change, held while voxd was down, was refused.

        Raises:
            ConfigValueError: If the reply carries an ``error``.
        """
        if self.error is None:
            return self
        told = "" if self.warning is None else f" (warning: {self.warning})"
        msg = f"{self.error}{told}"
        raise ConfigValueError(msg)

    def written(self) -> dict[str, str]:
        """Return the fields the daemon wrote, by name."""
        if self.vibe is not None:
            return self.vibe.resolve()
        fields = (("notify", self.notify), ("speak", self.speak))
        return {name: value for name, value in fields if value is not None}

    def to_wire(self) -> dict[str, object]:
        """Return the reply frame body, without its id."""
        body: dict[str, object] = {"type": "session_settings"}
        fields = (
            ("notify", self.notify),
            ("speak", self.speak),
            ("vibe", None if self.vibe is None else self.vibe.to_wire()),
            ("error", self.error),
            ("warning", self.warning),
        )
        body.update({name: value for name, value in fields if value is not None})
        return body

    @classmethod
    def from_wire(cls, frame: JsonObject) -> Self:
        """Read a reply frame; a field of the wrong type raises ``ValueError``."""
        vibe = frame.opt_object("vibe")
        return cls(
            notify=frame.opt_str("notify"),
            speak=frame.opt_str("speak"),
            vibe=None if vibe is None else VibeChange.from_wire(vibe),
            error=frame.opt_str("error"),
            warning=frame.opt_str("warning"),
        )
