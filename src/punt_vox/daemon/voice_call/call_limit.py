"""The longest a call may run, as a call_start request states it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

if TYPE_CHECKING:
    from punt_vox.daemon.voice_call.call_ending import CallEnding

__all__ = ["CallLimit"]

_MAX_SECONDS: Final = 24 * 60 * 60.0
_RANGE_MESSAGE: Final = (
    f"max_duration must be above 0 and at most {_MAX_SECONDS:.0f} seconds"
)


@final
class CallLimit:
    """A call's ``max_duration`` field: absent means the call has no time limit."""

    __slots__ = ("_seconds",)
    _seconds: float | None  # None: the request set no limit.

    def __new__(cls, seconds: float | None) -> Self:
        """Keep a limit of up to a day; refuse any other number.

        Raises:
            ValueError: When *seconds* is zero, negative, NaN or over a day.
        """
        if seconds is not None and not 0 < seconds <= _MAX_SECONDS:
            raise ValueError(_RANGE_MESSAGE)
        self = super().__new__(cls)
        self._seconds = None if seconds is None else float(seconds)
        return self

    @classmethod
    def from_wire(cls, msg: dict[str, object]) -> Self:
        """Read the request's ``max_duration``, in seconds.

        Raises:
            ValueError: When the field is not a number the constructor accepts.
        """
        if "max_duration" not in msg:
            return cls(None)
        value = msg["max_duration"]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("max_duration must be a number of seconds")
        # The integer goes to the constructor as it is: converting it first
        # would overflow for one beyond the float range, which compares fine.
        return cls(value)

    def apply_to(self, ending: CallEnding) -> None:
        """Have *ending* end its call after the limit; no limit leaves it alone."""
        if self._seconds is not None:
            ending.limit(self._seconds)

    @property
    def seconds(self) -> float | None:
        """Return the limit in seconds; None when the call has none."""
        return self._seconds
