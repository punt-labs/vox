"""The vibe reminder: ask voxd to count a prompt, and speak up when one is due.

The daemon holds the count, so two prompts arriving together are counted one
after the other. This module owns what the agent then reads, and records the
stable ``[vibe-trace]`` nudge event to :class:`VibeTraceLog` -- the durable
per-user file a human greps to prove the auto-vibe link fired (the hook
process's stderr is discarded by Claude Code).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.types.vibe_nudge import NudgeRequest
from punt_vox.core.vibe_trace import VibeTraceLog

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.core.types.vibe_nudge import NudgeReply
    from punt_vox.core.types.vox_config import VoxConfig

__all__ = ["NudgeHook"]

logger = logging.getLogger(__name__)


@final
class _PromptCount:
    """The count voxd holds for one repo."""

    __slots__ = ("_client", "_root")

    _client: Callable[[], SyncClient]
    _root: Path

    def __new__(cls, client: Callable[[], SyncClient], root: Path) -> Self:
        self = super().__new__(cls)
        self._client = client
        self._root = root
        return self

    def ask(self, *, reset: bool = False) -> NudgeReply | None:
        """Send one request, once; ``None`` (and a warning) when voxd did not count.

        Never retried: a request voxd did get would count the prompt twice.
        """
        request = NudgeRequest(repo=str(self._root), reset=reset)
        try:
            reply = self._client().vibe_nudge(request)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            logger.warning("vibe-nudge: prompt not counted: %s", exc)
            return None
        if reply.error is not None:
            logger.warning(
                "vibe-nudge: count not saved for %s: %s", self._root, reply.error
            )
            return None
        return reply


@final
class NudgeHook:
    """Count one prompt toward the auto-vibe reminder and emit it when due."""

    # Silent context injected as UserPromptSubmit additionalContext (never
    # spoken): the main agent, which sees the whole conversation, reads this and
    # sets the session vibe. A fixed string, not a random pool: the user never
    # hears it.
    REMINDER: ClassVar[str] = (
        "Vibe check: glance at how this session is going. If the mood has clearly "
        "shifted — smooth sailing, deep focus, grinding through failures, relief "
        "after a hard-won fix — call the vibe tool with a matching mood and tags. "
        "If nothing has changed, ignore this and carry on."
    )

    __slots__ = ("_count",)

    _count: _PromptCount

    def __new__(cls, client: Callable[[], SyncClient], root: Path) -> Self:
        """Create a nudge hook counting prompts for the repo at *root*."""
        self = super().__new__(cls)
        self._count = _PromptCount(client, root)
        return self

    def run(self, config: VoxConfig) -> dict[str, object] | None:
        """Return the reminder envelope, or ``None`` when none is due.

        The mood only colours synthesized speech, so with notifications or
        speech off the reminder has no audible effect: stay silent and leave the
        count untouched. A prompt voxd could not count is silent too.
        """
        if "n" in (config.notify, config.speak):
            return None
        return self._envelope(self._count.ask())

    def reset(self) -> None:
        """Start the count over, so it never leaks into the next session."""
        self._count.ask(reset=True)

    @staticmethod
    def _envelope(reply: NudgeReply | None) -> dict[str, object] | None:
        """Trace and return the reminder *reply* calls for; ``None`` when not due."""
        if reply is None or not reply.due:
            return None
        VibeTraceLog.default().record(
            f"nudge fired counter={reply.before + 1}->{reply.turns} mode={reply.mode}"
        )
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": NudgeHook.REMINDER,
            }
        }
