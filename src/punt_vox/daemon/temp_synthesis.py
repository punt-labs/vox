"""One synthesis request run into a temp file that no failure leaves behind."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.core.types.provider_protocols import (
        AudioRequest,
        AudioResult,
    )

__all__ = ["synthesize_to_temp"]


async def synthesize_to_temp(
    synthesize: Callable[[AudioRequest, Path], AudioResult],
    request: AudioRequest,
    chars_in: int,
    discards: Callable[[Path], Callable[[asyncio.Future[AudioResult]], object]],
) -> Path:
    """Synthesize *request* into a new temp file and return its non-empty path.

    The file is created before the provider runs, so any failure -- the
    provider raising, or the output coming back empty -- removes it before the
    error propagates; otherwise every failed request strands a file in the temp
    directory. A cancelled request removes it too, but only once the worker
    thread is done: the thread cannot be stopped, and it may write the file
    after the cancel lands.

    *synthesize* writes the request's audio to the path it is given, and runs in
    a worker thread. *chars_in* is the caller's text length before
    normalization: what an operator sent. *discards* builds the done-callback
    that removes an abandoned output once its worker thread finishes. The
    composition root supplies it, so this application module never names the
    adapter that touches the file system after a cancel.
    """
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        output_path = Path(tmp.name)
    work = asyncio.ensure_future(asyncio.to_thread(synthesize, request, output_path))
    try:
        # Shielded, so a cancel reaches this await and not the thread's
        # future, which then still completes when the thread does.
        await asyncio.shield(work)
        _require_nonempty(output_path, chars_in)
    except asyncio.CancelledError:
        work.add_done_callback(discards(output_path))
        raise
    except BaseException:
        output_path.unlink(missing_ok=True)
        raise
    return output_path


def _require_nonempty(output_path: Path, chars_in: int) -> None:
    """Reject a missing or empty output, which would poison the cache.

    Every identical request would get it, so it fails fast. The caller removes
    the file and logs the exception (traceback + fields) -- no separate log here.
    """
    try:
        synth_size = output_path.stat().st_size
    except OSError:
        synth_size = -1
    if synth_size > 0:
        return
    msg = (
        f"synthesis produced missing or empty output file: {output_path} "
        f"(size={synth_size}, chars_in={chars_in})"
    )
    raise RuntimeError(msg)
