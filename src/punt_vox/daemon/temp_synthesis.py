"""One synthesis request run into a temp file that no failure leaves behind."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from punt_vox.daemon.tts_client import TTSClient

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.provider_protocols import (
        AudioRequest,
        AudioResult,
        TTSProvider,
    )

__all__ = ["TempFileSynthesis"]


@final
class TempFileSynthesis:
    """Synthesize one request into a new temp file, removing it on any failure.

    The file is created before the provider runs, so any failure -- the
    provider raising, or the output coming back empty -- removes it before the
    error propagates; otherwise every failed request strands a file in the temp
    directory. A cancelled request removes it too, but only once the worker
    thread is done: the thread cannot be stopped, and it may write the file
    after the cancel lands.
    """

    __slots__ = ("_chars_in", "_client", "_discards", "_request")
    _client: TTSClient
    # Builds the done-callback that removes an abandoned output once its worker
    # thread finishes. The composition root supplies it, so this application
    # module never names the adapter that touches the file system after a cancel.
    _discards: Callable[[Path], Callable[[asyncio.Future[AudioResult]], object]]
    _request: AudioRequest
    # The caller's text length, before normalization: what an operator sent.
    _chars_in: int

    def __new__(
        cls,
        provider: TTSProvider,
        request: AudioRequest,
        chars_in: int,
        discards: Callable[[Path], Callable[[asyncio.Future[AudioResult]], object]],
    ) -> Self:
        """Create a temp file synthesis."""
        self = super().__new__(cls)
        self._client = TTSClient(provider)
        self._discards = discards
        self._request = request
        self._chars_in = chars_in
        return self

    async def run(self) -> Path:
        """Synthesize the request and return the path of the non-empty output."""
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            output_path = Path(tmp.name)
        work = asyncio.ensure_future(
            asyncio.to_thread(self._client.synthesize, self._request, output_path)
        )
        try:
            # Shielded, so a cancel reaches this await and not the thread's
            # future, which then still completes when the thread does.
            await asyncio.shield(work)
            self._require_nonempty(output_path)
        except asyncio.CancelledError:
            work.add_done_callback(self._discards(output_path))
            raise
        except BaseException:
            output_path.unlink(missing_ok=True)
            raise
        return output_path

    def _require_nonempty(self, output_path: Path) -> None:
        """Reject a missing or empty synthesis output; caching it would poison.

        every identical request, so it fails fast. The caller removes the file
        and logs the exception (traceback + fields) -- no separate log here.
        """
        try:
            synth_size = output_path.stat().st_size
        except OSError:
            synth_size = -1
        if synth_size > 0:
            return
        msg = (
            f"synthesis produced missing or empty output file: {output_path} "
            f"(size={synth_size}, chars_in={self._chars_in})"
        )
        raise RuntimeError(msg)
