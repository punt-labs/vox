"""``vox provider`` -- list or set the TTS provider.

The command is a callable object (:class:`ProviderCommand`) so both
surfaces share one instance and the ratchet counts the class-per-command
shape the rest of vox uses (see
:class:`~punt_vox.mcp.switches.ProviderTool`).
"""

from __future__ import annotations

from typing import Self, final

from punt_vox.cli.commands._result import CommandResult, Ctx, SwitchList
from punt_vox.cli.commands.selection import SelectionExchange
from punt_vox.core.types.provider_names import PROVIDER_NAMES
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import VoiceTriple


@final
class ProviderCommand:
    """List or set the TTS provider."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a provider command."""
        return super().__new__(cls)

    async def __call__(self, ctx: Ctx, name: str | None = None) -> CommandResult:
        """List the five providers, or ask the daemon to select *name*.

        No arg: list ``elevenlabs``, ``openai``, ``polly``, ``say``, ``espeak``,
        marking the provider the daemon holds for this repo.

        Name given: send the daemon a provider-only request and show the whole
        triple it answers with, and the result code. The daemon cascades the
        model and voice, and refuses a provider it cannot use.
        """
        exchange = SelectionExchange(ctx)
        if name is None:
            return exchange.read(self._listing)
        return exchange.change(SelectionRequest(provider=name, repo=ctx.repo))

    @staticmethod
    def _listing(held: VoiceTriple) -> CommandResult:
        listing = SwitchList(names=PROVIDER_NAMES, current=held.provider)
        return CommandResult(text=listing.render(), json_data=listing.payload())


provider: ProviderCommand = ProviderCommand()
