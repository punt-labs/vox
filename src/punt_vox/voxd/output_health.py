"""Path-free diagnostics for the daemon's album output directories."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from concurrent.futures import Future
from threading import Thread
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.music_directory import MusicDirectory

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.core.types.health import OutputDiagnostics, OutputVerdict

logger = logging.getLogger(__name__)

_PROBE_TIMEOUT_S = 1.0


@final
class OutputHealth:
    """Probe the actual root wired into the daemon's album store."""

    __slots__ = ("_pending", "_root")
    _pending: asyncio.Future[OutputDiagnostics | None] | None
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Create a probe for the album store at *root*."""
        self = super().__new__(cls)
        self._pending = None
        self._root = root
        return self

    def probe(self) -> OutputDiagnostics:
        """Return output-directory verdicts without sending paths to clients."""
        root = self._root
        return {
            "output_dir": self._output_status(root),
            "music_dir_missing": self._music_dir_missing(root),
        }

    async def probe_within_budget(self) -> OutputDiagnostics | None:
        """Bound the wait and reuse the pending probe if storage is still busy."""
        if self._pending is None or self._pending.done():
            result: Future[OutputDiagnostics | None] = Future()
            Thread(
                target=self._complete_probe,
                args=(self.probe, result),
                name="vox-output-health",
                daemon=True,
            ).start()
            self._pending = asyncio.wrap_future(result)
        try:
            return await asyncio.wait_for(
                asyncio.shield(self._pending), timeout=_PROBE_TIMEOUT_S
            )
        except TimeoutError:
            logger.warning("Timed out checking the album output directories")
            return None

    @staticmethod
    def _complete_probe(
        probe: Callable[[], OutputDiagnostics],
        result: Future[OutputDiagnostics | None],
    ) -> None:
        """Run *probe* on the worker thread; a failure resolves *result* to None."""
        verdict: OutputDiagnostics | None
        try:
            verdict = probe()
        except Exception:
            logger.exception("Could not check the album output directories")
            verdict = None
        result.set_result(verdict)

    @staticmethod
    def _music_dir_missing(root: Path) -> bool:
        try:
            music = MusicDirectory.resolve()
            return (
                root.resolve().is_relative_to(music.resolve())
                and OutputHealth._existing_ancestor(music) != music
            )
        except (OSError, RuntimeError):
            logger.warning("Could not check the music directory", exc_info=True)
            return False

    @staticmethod
    def _output_status(root: Path) -> OutputVerdict:
        try:
            directory = OutputHealth._existing_ancestor(root)
            if directory == root:
                OutputHealth._write_probe(directory)
                return "writable"
            with tempfile.TemporaryDirectory(dir=directory) as probe_dir:
                OutputHealth._write_probe(probe_dir)
        except OSError:
            logger.warning(
                "Could not write to the album output directory", exc_info=True
            )
            return "not_writable"
        return "absent"

    @staticmethod
    def _write_probe(directory: str | Path) -> None:
        with tempfile.TemporaryFile(buffering=0, dir=directory) as probe:
            probe.write(b"ok")

    @staticmethod
    def _existing_ancestor(path: Path) -> Path:
        for candidate in (path, *path.parents):
            try:
                candidate.lstat()
            except FileNotFoundError:
                continue
            candidate.stat()
            return candidate
        raise FileNotFoundError(path)
