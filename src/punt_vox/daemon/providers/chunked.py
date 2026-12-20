"""Shared chunked synthesis: split text, synthesize chunks, stitch."""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Self, final

from punt_vox.daemon.text_splitter import TextSplitter
from punt_vox.daemon.tts_client import stitch_audio

__all__ = ["ChunkedSynthesis"]

logger = logging.getLogger(__name__)


@final
class ChunkedSynthesis:
    """Synthesize text longer than a provider's limit as stitched chunks."""

    __slots__ = ("_splitter",)

    _splitter: TextSplitter

    def __new__(cls, char_limit: int) -> Self:
        """Create a synthesis that keeps every chunk within *char_limit*."""
        self = super().__new__(cls)
        self._splitter = TextSplitter(char_limit)
        return self

    def synthesize(
        self,
        text: str,
        synthesize_chunk: Callable[[str, Path], None],
        output_path: Path,
    ) -> None:
        """Split *text*, synthesize each chunk, then stitch into *output_path*."""
        chunks = self._splitter.split(text)
        self._require_speakable(text, chunks)
        logger.debug("Chunked %d chars into %d parts", len(text), len(chunks))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            paths: list[Path] = []
            for i, chunk in enumerate(chunks):
                chunk_path = tmp_dir / f"chunk_{i:04d}.mp3"
                synthesize_chunk(chunk, chunk_path)
                paths.append(chunk_path)
            stitch_audio(paths, output_path, pause_ms=0)

    @staticmethod
    def _require_speakable(text: str, chunks: list[str]) -> None:
        """Raise when splitting *text* left nothing to synthesize."""
        if not chunks:
            # Whitespace-only text over the limit splits into nothing to speak.
            msg = f"no speakable text in {len(text)} chars"
            raise ValueError(msg)
