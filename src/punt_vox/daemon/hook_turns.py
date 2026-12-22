"""The conversation of one session: its goal, last reply and recent exchanges."""

from __future__ import annotations

from collections.abc import Callable
from typing import Self, final

from punt_vox.core.hook_context_projection import HookText
from punt_vox.daemon.hook_exchanges import Exchange, HookExchanges
from punt_vox.daemon.hook_exchanges.utterance import Utterance
from punt_vox.daemon.hook_prompt_text import PromptText

__all__ = ["HookTurns"]


@final
class HookTurns:
    """Fold prompts and replies, each ordered by sender sequence, not arrival."""

    __slots__ = ("_assistant", "_exchanges", "_goal", "_prompt_seq")
    _assistant: tuple[int, str]
    _exchanges: HookExchanges
    _goal: tuple[int, str]
    _prompt_seq: int  # Newest prompt of any text; an empty one still ends a tool.

    def __new__(cls) -> Self:
        """Start with no turns."""
        self = super().__new__(cls)
        self._assistant = (0, "")
        self._exchanges = HookExchanges()
        self._goal = (0, "")
        self._prompt_seq = 0
        return self

    def prompt(self, sequence: int, raw: object) -> None:
        """Fold a submitted prompt: a command is no goal and no exchange."""
        self._prompt_seq = max(self._prompt_seq, sequence)
        prompt = PromptText(raw)
        if prompt.is_command:
            self._exchanges.command(sequence)
            return
        self._goal = self._newest(self._goal, sequence, HookText(prompt.words).clip())
        self._exchanges.prompt(Utterance(sequence, HookText(prompt.typed()).whole()))

    def stop(self, sequence: int, raw: object) -> None:
        """Fold the assistant's reply that ended a turn."""
        text = HookText(raw).clip()
        self._assistant = self._newest(self._assistant, sequence, text)
        if whole := HookText(raw).whole():
            self._exchanges.reply(Utterance(sequence, whole))

    def settle(self, has_gap: Callable[[int, int], bool]) -> None:
        """Drop the replies that can never be read; see ``HookExchanges.settle``."""
        self._exchanges.settle(has_gap)

    def restore(
        self, result: tuple[int, str], goal: tuple[int, str], prompt_seq: int
    ) -> None:
        """Restore the durable fields; the exchanges are never persisted."""
        self._assistant, self._goal, self._prompt_seq = result, goal, prompt_seq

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
