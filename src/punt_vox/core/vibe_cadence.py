"""How often the agent is reminded to look at the session's mood."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.vibe_nudge import NudgeReply

if TYPE_CHECKING:
    from punt_vox.core.types.session_view import SessionView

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

    def advance(
        self, held: SessionView, turns: int, *, reset: bool = False
    ) -> NudgeReply:
        """Return the count after one more prompt in a session that stood at *turns*.

        *held* is what the session goes by. A prompt that does not count leaves
        the count where it stands. The one that reaches the threshold is due a
        reminder and starts the count over.
        *reset* starts it over whatever the settings, with no reminder.
        """
        mode = held.vibe.mode
        if reset:
            return NudgeReply(mode=mode, before=turns, turns=0)
        if not self._counts(held):
            return NudgeReply(mode=mode, before=turns, turns=turns)
        due = turns + 1 >= self._threshold
        return NudgeReply(
            mode=mode, before=turns, turns=0 if due else turns + 1, due=due
        )

    @staticmethod
    def _counts(held: SessionView) -> bool:
        """Return whether a reminder could matter to a session with *held* settings.

        The user owns the vibe in ``manual`` and there is none in ``off``. The
        mood only colours synthesized speech, so with notifications or speech
        off nobody would hear it. A directory with no vox settings is silent.
        """
        audible = held.configured and "n" not in (held.notify, held.speak)
        return audible and held.vibe.mode == "auto"
