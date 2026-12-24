"""Voxd speech boundary for the Claude Code hook handlers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

from punt_vox.client.play_result import PlayResult
from punt_vox.core.client_errors import VoxdConnectionError, VoxdProtocolError
from punt_vox.core.session_spec import SessionSpec
from punt_vox.core.types.synthesis import SynthesisSpec

if TYPE_CHECKING:
    from collections.abc import Callable
    from logging import Logger

    from punt_vox.client.sync_protocol import SyncClient
    from punt_vox.core.types.session_view import SessionView


class HookSpeech:
    """Translate configured hook speech into one daemon request."""

    __slots__ = ("_client", "_logger")
    _client: Callable[[], SyncClient]
    _logger: Logger

    def __new__(cls, client: Callable[[], SyncClient], logger: Logger) -> Self:
        """Bind the client factory and hook log sink."""
        self = super().__new__(cls)
        self._client = client
        self._logger = logger
        return self

    def speak(self, text: str, config: SessionView) -> None:
        """Synthesize and play a phrase via voxd.

        The request names no provider, model or voice: voxd fills them from the
        choice it holds for this repo. A hook has no caller to answer, so a
        refusal (no usable provider) is logged as a WARNING in ``vox.log`` and
        no audio plays. A missing daemon never crashes a hook either. Speech a
        live voice call dropped is a WARNING too, since the hook went quiet.
        """
        spec = SessionSpec.for_cwd(config.vibe.tags).fill(SynthesisSpec(rate=90))
        try:
            result = self._client().synthesize(text, spec)
        except (VoxdConnectionError, VoxdProtocolError) as exc:
            self._logger.warning("hook speech skipped: %s", exc)
            return
        self._report_drop("speech", result.dropped)

    def chime(self, signal: str) -> PlayResult:
        """Play the chime *signal* via voxd, surviving a missing daemon.

        Return what became of it: a chime a live voice call dropped carries
        ``dropped``; one that never reached a daemon reports none.
        """
        try:
            result = self._client().chime(signal)
        except (VoxdConnectionError, VoxdProtocolError):
            self._logger.warning("voxd not running, skipping chime")
            return PlayResult()
        self._report_drop(f"chime {signal}", result.dropped)
        return result

    def _report_drop(self, what: str, dropped: str | None) -> None:
        """Log at WARNING that a voice call kept *what* from playing, if it did."""
        if dropped is not None:
            self._logger.warning("hook %s dropped by %s", what, dropped)
