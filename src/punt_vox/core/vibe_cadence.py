"""How often the agent is reminded to look at the session's mood."""

from __future__ import annotations

from typing import Self, final

from punt_vox.core.types.vibe_nudge import NudgeReply

__all__ = ["DEFAULT_THRESHOLD", "VibeCadence"]

DEFAULT_THRESHOLD = 5


@final
class VibeCadence:
    """Call for a reminder on every ``threshold``-th prompt while the vibe is auto."""

    __slots__ = ("_threshold",)

    _threshold: int

    def __new__(cls, threshold: int = DEFAULT_THRESHOLD) -> Self:
        """Create a cadence.

        Raises:
            ValueError: If threshold is less than one.
        """
        if threshold < 1:
            msg = f"threshold must be at least 1, got {threshold}"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._threshold = threshold
        return self

    def advance(self, mode: str, turns: int, *, reset: bool = False) -> NudgeReply:
        """Return the count after one more prompt in *mode*, from *turns*.

        Outside ``auto`` the count stands still and nothing is due: the user
        owns the vibe in ``manual`` and there is none in ``off``. In ``auto``
        the prompt that reaches the threshold is due a reminder and starts the
        count over. *reset* starts it over in any mode, with no reminder.
        """
        if reset:
            return NudgeReply(mode=mode, before=turns, turns=0)
        if mode != "auto":
            return NudgeReply(mode=mode, before=turns, turns=turns)
        due = turns + 1 >= self._threshold
        return NudgeReply(
            mode=mode, before=turns, turns=0 if due else turns + 1, due=due
        )
