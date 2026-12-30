"""The mpv JSON-IPC value types -- command, response, event, and end-file reason.

The program tier drives one persistent ``mpv`` process over its JSON IPC socket
(``docs/mpv-program-player.md``). Three value objects frame that wire, and one
enum names the ways a loaded part can end:

* :class:`MpvCommand` is an outbound command (``loadfile``/``set_property``/
  ``get_property``/``stop``/``quit``); it serialises itself with a caller-assigned
  ``request_id``.
* :class:`MpvResponse` is the reply mpv sends for a command bearing that id.
* :class:`MpvEvent` is an unsolicited event (the one that matters is
  ``end-file``, discriminated by its :class:`EndFileReason`).
* :class:`EndFileReason` is the mpv ``end-file`` reason, plus the synthetic
  ``crashed`` the reader injects on socket EOF (a crash emits no ``end-file``),
  so the one channel the loop awaits carries every way a part can end.

These are pure value types (PY-IC-9): no socket, no I/O, no state machine. The
connection that uses them lives in ``daemon/programs/mpv/``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self, final

from punt_vox.core.types.programs.end_file_reason import EndFileReason
from punt_vox.core.types.programs.wire import JsonObject

__all__ = [
    "EndFileReason",
    "MpvArg",
    "MpvCommand",
    "MpvEvent",
    "MpvResponse",
]

type MpvArg = str | int | float | bool
"""A single element of an mpv command array -- a string, number, or JSON bool."""

_LOAD_REPLACE = "replace"
_SUCCESS = "success"
_MS_PER_SECOND = 1000


@final
@dataclass(frozen=True, slots=True)
class MpvCommand:
    """An outbound mpv IPC command, framed with a caller-assigned ``request_id``."""

    args: tuple[MpvArg, ...]

    @classmethod
    def loadfile(cls, path: str) -> Self:
        """Return a ``loadfile <path> replace`` command -- play ``path`` now.

        Whether the loaded part starts paused is carried by mpv's global
        ``pause`` property, not a per-file option: the player sets ``pause`` to
        match the suspension flag *before* this load (Fork B), so a prev/next or
        post-crash reload while paused loads paused without depending on a newer
        mpv's ``loadfile`` options argument. Keeping the command to the
        three-element form holds the IPC contract at the pinned minimum version.
        """
        return cls(("loadfile", path, _LOAD_REPLACE))

    @classmethod
    def set_pause(cls, *, paused: bool) -> Self:
        """Return a ``set_property pause <bool>`` command (click-free suspend)."""
        return cls(("set_property", "pause", paused))

    @classmethod
    def set_speed(cls, speed: float) -> Self:
        """Return a ``set_property speed`` command; mpv keeps the pitch."""
        return cls(("set_property", "speed", speed))

    @classmethod
    def skip(cls, seconds: int) -> Self:
        """Return a ``seek`` command that moves by *seconds* of the recording."""
        return cls(("seek", seconds, "relative+exact"))

    @classmethod
    def seek(cls, seconds: float) -> Self:
        """Return a ``seek`` command that goes to *seconds* into the recording."""
        return cls(("seek", seconds, "absolute+exact"))

    @classmethod
    def get_property(cls, name: str) -> Self:
        """Return a ``get_property <name>`` command; the reply carries the value."""
        return cls(("get_property", name))

    @classmethod
    def observe_property(cls, observer: int, name: str) -> Self:
        """Return an ``observe_property`` command -- an event on each change."""
        return cls(("observe_property", observer, name))

    @classmethod
    def stop(cls) -> Self:
        """Return a ``stop`` command -- unload the current file, return to idle."""
        return cls(("stop",))

    @classmethod
    def quit(cls) -> Self:
        """Return a ``quit`` command -- ask mpv to exit gracefully (shutdown)."""
        return cls(("quit",))

    def framed(self, request_id: int) -> bytes:
        """Return the newline-terminated JSON frame for the wire."""
        payload: dict[str, object] = {
            "command": list(self.args),
            "request_id": request_id,
        }
        return (JsonObject(payload, "mpv command").compact() + "\n").encode()


@final
@dataclass(frozen=True, slots=True)
class MpvResponse:
    """mpv's reply to a command: the request id it answers, its status, its data."""

    request_id: int
    error: str
    data: object = None  # the property's value; None for a command that returns none

    @property
    def ok(self) -> bool:
        """Return whether mpv accepted the command (``error == "success"``)."""
        return self.error == _SUCCESS

    def number(self) -> float:
        """Return the number mpv answered with.

        Raises:
            ValueError: If mpv refused the command or answered with something else.
        """
        if isinstance(self.data, bool) or not isinstance(self.data, int | float):
            raise self._unexpected("a number")
        return self.data

    def milliseconds(self) -> int:
        """Return the time mpv answered with, which it gives in seconds.

        Raises:
            ValueError: If mpv refused the command or answered with something else.
        """
        return round(self.number() * _MS_PER_SECOND)

    def flag(self) -> bool:
        """Return the yes or no mpv answered with.

        Raises:
            ValueError: If mpv refused the command or answered with something else.
        """
        if not isinstance(self.data, bool):
            raise self._unexpected("a boolean")
        return self.data

    def _unexpected(self, wanted: str) -> ValueError:
        return ValueError(f"mpv answered {self.error!r}, not {wanted}")

    @classmethod
    def from_object(cls, obj: JsonObject) -> Self:
        """Build a response from a parsed reply object, raising if malformed.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        return cls(
            request_id=obj.require_int("request_id"),
            error=obj.require_str("error"),
            data=obj.opt_value("data"),
        )


@final
@dataclass(frozen=True, slots=True)
class MpvEvent:
    """An unsolicited mpv event; ``reason`` is set only for ``end-file``."""

    name: str
    reason: EndFileReason | None  # the end-file discriminant; None for other events

    @classmethod
    def from_object(cls, obj: JsonObject) -> Self:
        """Build an event from a parsed event object, raising if malformed.

        An ``end-file`` carries a ``reason``; every other event has none. An
        unrecognized reason folds to ``eof`` (the advancing class) via
        :meth:`EndFileReason.from_wire`, so a newer mpv's ``unknown`` reason
        advances the loop rather than hanging the current part. A genuinely
        malformed event -- an end-file missing its ``reason`` field -- still
        raises, and the reader drops the line without resolving a bogus outcome.

        Raises:
            ValueError: If a supplied wire field is missing, malformed, or has the wrong
                type.
        """
        name = obj.require_str("event")
        if name != "end-file":
            return cls(name=name, reason=None)
        return cls(name=name, reason=EndFileReason.from_wire(obj.require_str("reason")))
