"""Choose the production call launcher and give it to the worker routes.

The worker context and the call handlers sit in the adapters ring and take a
launcher factory; this entry-ring module is where the production one is built:
the ElevenLabs agent from the environment key, the user's calls directory as
the trace directory, and the real conversation opener.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.paths import calls_dir
from punt_vox.voxd.voice_agent.session import Conversation
from punt_vox.voxd.voice_call.agent_operations import AgentOperations
from punt_vox.voxd.voice_call.launcher import CallLauncher
from punt_vox.voxd.workers.context import WorkerContext

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager, ExitStack

    from punt_vox.voxd.call_line import CallLine
    from punt_vox.voxd.playback import PlaybackQueue
    from punt_vox.voxd.types import MessageHandler
    from punt_vox.voxd.voice_call.call_services import CallServices
    from punt_vox.voxd.voice_call.progress import ProgressEvents

__all__ = ["CallComposition", "ProductionLaunchers"]


@final
class ProductionLaunchers:
    """Build the production launcher for each call services bundle."""

    __slots__ = ("_hold_music",)
    _hold_music: Callable[[], AbstractContextManager[None]]

    def __new__(cls, hold_music: Callable[[], AbstractContextManager[None]]) -> Self:
        """Create the factory; ``hold_music`` plays while a call connects."""
        self = super().__new__(cls)
        self._hold_music = hold_music
        return self

    def __call__(
        self, services: CallServices, progress: ProgressEvents
    ) -> CallLauncher:
        """Return the production launcher over ``services``, reporting progress."""
        return CallLauncher(
            services,
            AgentOperations(None),
            progress=progress,
            hold_music=self._hold_music,
            trace_dir=calls_dir(),
            opener=Conversation.open,
        )

    def __repr__(self) -> str:
        return f"ProductionLaunchers({self._hold_music!r})"


@final
class CallComposition:
    """Route workers, hooks and calls, calls launched by the production factory."""

    __slots__ = ()

    @staticmethod
    def routes(
        playback: PlaybackQueue,
        lifetime: ExitStack
        | None = None,  # PY-TS-14: standalone routes lack a lifespan.
        *,
        hold_music: Callable[[], AbstractContextManager[None]],
        call_line: CallLine,
    ) -> dict[str, MessageHandler]:
        """Return the worker, hook and call routes over the production launcher."""
        return WorkerContext.handlers(
            playback,
            lifetime,
            launchers=ProductionLaunchers(hold_music),
            call_line=call_line,
        )
