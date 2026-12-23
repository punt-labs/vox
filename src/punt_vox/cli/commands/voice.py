"""``vox voice`` -- list or set the voice of the daemon's current provider."""

from __future__ import annotations

from typing import Self, final

from punt_vox.cli.commands._result import CommandResult, Ctx, SwitchList
from punt_vox.cli.commands.selection import SelectionExchange
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_request import SelectionRequest
from punt_vox.core.types.voice_selection import VoiceTriple
from punt_vox.core.voice_target import VoiceTarget


@final
class VoiceCommand:
    """List a provider's voices or set the current provider's voice."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create a voice command."""
        return super().__new__(cls)

    async def __call__(
        self, ctx: Ctx, name: str | None = None, provider: str | None = None
    ) -> CommandResult:
        """List the roster (no arg) or ask the daemon to select the voice *name*.

        Listing shows the voices of *provider*, or of the provider the daemon
        holds for this repo. Setting sends a voice-only request, so *provider*
        cannot ride with it: the provider is chosen by ``vox provider``. A stray
        leading ``@`` is stripped from *name* and a blank name is refused.
        """
        exchange = SelectionExchange(ctx)
        if name is None:
            return exchange.read(lambda held: self._list(ctx, held, provider))
        if provider is not None:
            return self._provider_refusal(provider)
        voice = SynthesisSpec.normalize_voice(name)
        if voice is None:
            return CommandResult.failure("voice name is empty")
        return exchange.change(SelectionRequest(voice=voice, repo=ctx.repo))

    @staticmethod
    def _provider_refusal(provider: str) -> CommandResult:
        return CommandResult.usage(
            f"cannot set a voice for provider {provider!r}: a voice belongs to "
            f"the daemon's current provider. Run 'vox provider {provider}' first."
        )

    @staticmethod
    def _list(ctx: Ctx, held: VoiceTriple, provider: str | None) -> CommandResult:
        """List the roster of *provider*, else of the held provider and model."""
        listing = _VoiceListing(held, provider)
        return listing.render(ctx.client.voices(listing.target()))


@final
class _VoiceListing:
    """The voices of one provider, shown beside the voice the daemon holds."""

    __slots__ = ("_held", "_provider")

    _held: VoiceTriple
    _provider: str

    def __new__(cls, held: VoiceTriple, provider: str | None) -> Self:
        """List *provider*'s voices, or those of the held provider when absent."""
        self = super().__new__(cls)
        self._held = held
        self._provider = provider or held.provider
        return self

    def target(self) -> VoiceTarget:
        """Return the roster to fetch: the held model only for the held provider."""
        held = self._held
        return VoiceTarget.for_listing(
            self._provider, held.provider, held.model or None
        )

    def render(self, roster: list[str]) -> CommandResult:
        """Return *roster* marking the held voice, when this is the held provider."""
        own = self._provider.lower() == self._held.provider.lower()
        listing = SwitchList(
            names=tuple(roster), current=self._held.voice if own else None
        )
        return CommandResult(
            text=listing.render(),
            json_data=listing.payload() | {"provider": self._provider},
        )


voice: VoiceCommand = VoiceCommand()
