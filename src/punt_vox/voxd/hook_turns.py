"""The conversation of one session: its goal, last reply and recent exchanges."""

from __future__ import annotations

import logging
from typing import Self, final

from punt_vox.voxd.hook_context_projection import HookText
from punt_vox.voxd.hook_exchanges import MESSAGE_CHARS, Exchange, HookExchanges
from punt_vox.voxd.hook_prompt_text import PromptText

__all__ = ["HookTurns"]

logger = logging.getLogger(__name__)


@final
class HookTurns:
    """Fold prompts and replies, each ordered by sender sequence, not arrival."""

    __slots__ = ("_assistant", "_exchanges", "_goal", "_prompt_seq", "_restored")
    _assistant: tuple[int, str]
    _exchanges: HookExchanges
    _goal: tuple[int, str]
    _restored: bool  # The durable fields came from a checkpoint; exchanges did not.
    _prompt_seq: int  # Newest prompt of any text; an empty one still ends a tool.

    def __new__(cls) -> Self:
        """Start with no turns; the exchanges are bounded by memory, not by count."""
        self = super().__new__(cls)
        self._assistant = (0, "")
        self._exchanges = HookExchanges()
        self._goal = (0, "")
        self._restored = False
        self._prompt_seq = 0
        return self

    def prompt(self, sequence: int, raw: object) -> None:
        """Fold a submitted prompt: a command is no goal and no exchange."""
        self._prompt_seq = max(self._prompt_seq, sequence)
        prompt = PromptText(raw)
        if prompt.is_command:
            self._exchanges.command(sequence)
            return
        self._goal = self._newest(self._goal, sequence, HookText.clip(prompt.words))
        spoken = prompt.spoken()
        self._exchanges.prompt(
            sequence,
            HookText.clip(spoken, limit=MESSAGE_CHARS),
            clipped=self._clipped("prompt", spoken),
        )

    def stop(self, sequence: int, raw: object) -> None:
        """Fold the assistant's reply that ended a turn."""
        text = HookText.clip(raw)
        self._assistant = self._newest(self._assistant, sequence, text)
        if text := HookText.clip(raw, limit=MESSAGE_CHARS):
            self._exchanges.reply(sequence, text, clipped=self._clipped("reply", raw))

    @staticmethod
    def _clipped(kind: str, raw: object) -> bool:
        """Return whether ``raw`` is cut at the store, logging the clip once."""
        if not isinstance(raw, str) or len(raw) <= MESSAGE_CHARS:
            return False
        logger.info(
            "Hook exchange: a %s of %d characters was clipped to %d",
            kind,
            len(raw),
            MESSAGE_CHARS,
        )
        return True

    def restore(
        self, result: tuple[int, str], goal: tuple[int, str], prompt_seq: int
    ) -> None:
        """Restore the durable fields; the exchanges are never persisted."""
        self._assistant, self._goal, self._prompt_seq = result, goal, prompt_seq
        self._restored = True

    def earlier_lost(self) -> str:
        """Return why the oldest turns are not held, or nothing when all are."""
        if self._restored:
            return "the daemon restarted, and turns before then are not held"
        if self._exchanges.dropped:
            return (
                f"the {self._exchanges.dropped} oldest turns were dropped to "
                "bound the daemon's memory"
            )
        return ""

    @property
    def goal(self) -> tuple[int, str]:
        """Return the newest goal and the sequence it arrived at."""
        return self._goal

    @property
    def assistant(self) -> tuple[int, str]:
        """Return the newest nonempty reply and its sequence."""
        return self._assistant

    @property
    def prompt_seq(self) -> int:
        """Return the newest prompt sequence of any text."""
        return self._prompt_seq

    def exchanges(self) -> tuple[Exchange, ...]:
        """Return the recent exchanges, oldest first."""
        return self._exchanges.recent()

    @staticmethod
    def _newest(previous: tuple[int, str], sequence: int, text: str) -> tuple[int, str]:
        return (sequence, text) if sequence > previous[0] and text else previous
