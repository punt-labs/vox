"""One ``select_voice`` exchange, and how a reply to it is shown."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from punt_vox.cli.commands._result import CommandResult, Ctx
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import (
    SelectionResult,
    VoiceSelection,
    VoiceTriple,
)

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["SelectionExchange", "SelectionReport"]

_REFUSED = frozenset(
    {
        SelectionResult.no_credentials,
        SelectionResult.empty_roster,
        SelectionResult.unknown_model,
        SelectionResult.unknown_voice,
        SelectionResult.nothing_usable,
    }
)


@final
@dataclass(frozen=True, slots=True)
class SelectionReport:
    """The daemon's reply, as the command's result.

    A refusal fails the command and still shows the triple the daemon holds,
    which the refused request did not change. ``nothingUsable`` holds no triple.
    """

    reply: VoiceSelection

    @property
    def refused(self) -> bool:
        """Return whether the daemon refused the request."""
        return self.reply.result in _REFUSED

    def result(self) -> CommandResult:
        """Return the reply as a command result: the triple, the code, any message."""
        if self.refused:
            return CommandResult(
                text=self._text(),
                json_data=self._fields() | {"error": self._refusal()},
                error=True,
                exit_code=1,
            )
        return CommandResult(text=self._text(), json_data=self._fields())

    def _refusal(self) -> str:
        return self.reply.message or f"selection refused: {self.reply.result.value}"

    def _fields(self) -> dict[str, object]:
        reply = self.reply
        triple = {} if reply.triple is None else reply.triple.to_record()
        return {
            **triple,
            "result": reply.result.value,
            "reselected": reply.reselected,
            "message": reply.message,
        }

    def _text(self) -> str:
        reply = self.reply
        lines = [f"Error: {self._refusal()}"] if self.refused else []
        if reply.triple is not None:
            lines += [
                f"provider: {reply.triple.provider}",
                f"model: {reply.triple.model}",
                f"Speaker: {reply.triple.voice}",
            ]
        lines.append(f"result: {reply.result.value}")
        if reply.message and not self.refused:
            lines.append(reply.message)
        return "\n".join(lines)


@final
class SelectionExchange:
    """Send the daemon one request for a command and show what it answers."""

    __slots__ = ("_ctx",)

    _ctx: Ctx

    def __new__(cls, ctx: Ctx) -> Self:
        """Exchange over *ctx*'s daemon, acting for its repo."""
        self = super().__new__(cls)
        self._ctx = ctx
        return self

    def change(self, request: SelectionRequest) -> CommandResult:
        """Send *request* and return the daemon's reply as the result."""
        return self._ask(request, lambda reply: SelectionReport(reply).result())

    def read(self, listing: Callable[[VoiceTriple], CommandResult]) -> CommandResult:
        """Read the choice and return what *listing* makes of it.

        A refusal (nothing usable) fails instead of reaching *listing*.
        """
        request = SelectionRequest(repo=self._ctx.repo)
        return self._ask(request, lambda reply: self._listed(reply, listing))

    @staticmethod
    def _listed(
        reply: VoiceSelection, listing: Callable[[VoiceTriple], CommandResult]
    ) -> CommandResult:
        report = SelectionReport(reply)
        if report.refused or reply.triple is None:
            return report.result()
        return listing(reply.triple)

    def _ask(
        self,
        request: SelectionRequest,
        show: Callable[[VoiceSelection], CommandResult],
    ) -> CommandResult:
        try:
            return show(self._ctx.client.select_voice(request))
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            return CommandResult.failure(str(exc))
