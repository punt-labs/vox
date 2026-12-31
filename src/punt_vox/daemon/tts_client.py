"""Provider-agnostic TTS client: batching, pair stitching, merging."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import Literal, Self

from punt_vox.core.types.provider_protocols import (
    AudioRequest,
    AudioResult,
    MergeStrategy,
    TTSProvider,
    generate_filename,
)

__all__ = ["Stitch", "TTSClient"]

type Stitch = Callable[[list[Path], Path, int], None]
"""Join MP3 files into one, with the given milliseconds of silence between them."""


class TTSClient:
    """Provider-agnostic orchestrator for TTS operations.

    Delegates individual synthesis calls to the given TTSProvider and
    handles batching, pair stitching, and merging.
    """

    __slots__ = ("_provider", "_stitch")

    _provider: TTSProvider
    _stitch: Stitch

    def __new__(cls, provider: TTSProvider, stitch: Stitch) -> Self:
        """Create a client that speaks through *provider* and joins with *stitch*."""
        self = super().__new__(cls)
        self._provider = provider
        self._stitch = stitch
        return self

    def synthesize(self, request: AudioRequest, output_path: Path) -> AudioResult:
        """Synthesize a single text to an audio file."""
        result = self._provider.synthesize(request, output_path)
        self._stitch([output_path], output_path, 0)
        return result

    def synthesize_batch(
        self,
        requests: list[AudioRequest],
        output_dir: Path,
        merge_strategy: MergeStrategy = MergeStrategy.ONE_FILE_PER_INPUT,
        pause_ms: int = 500,
    ) -> list[AudioResult]:
        """Synthesize multiple texts, optionally merging into one file.

        Args:
            requests: List of synthesis requests.
            output_dir: Directory for output files.
            merge_strategy: Whether to produce separate files or one
                merged file.
            pause_ms: Pause duration in milliseconds between segments
                when merging into a single file.

        Returns:
            List of AudioResult. When merge_strategy is
            ONE_FILE_PER_BATCH, the list contains a single result.
        """
        if not requests:
            return []

        output_dir.mkdir(parents=True, exist_ok=True)

        if merge_strategy == MergeStrategy.ONE_FILE_PER_INPUT:
            return self._synthesize_batch_separate(requests, output_dir)
        segments = (
            (req.text, partial(self._provider.synthesize, req)) for req in requests
        )
        return self._merge_batch(segments, output_dir, pause_ms, kind="batch")

    def synthesize_pair(
        self,
        first: AudioRequest,
        second: AudioRequest,
        output_path: Path,
        pause_ms: int = 500,
    ) -> AudioResult:
        """Synthesize two requests and stitch them with a pause.

        Produces a single MP3: [first audio] [pause] [second audio].
        """
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            path_1 = tmp_dir / "part1.mp3"
            path_2 = tmp_dir / "part2.mp3"

            result_1 = self._provider.synthesize(first, path_1)
            result_2 = self._provider.synthesize(second, path_2)

            self._stitch([path_1, path_2], output_path, pause_ms)

        voice_parts = [v for v in (result_1.voice, result_2.voice) if v]
        combined_voice = "+".join(voice_parts) if voice_parts else None
        return AudioResult(
            path=output_path,
            text=f"{first.text} | {second.text}",
            provider=result_1.provider,
            voice=combined_voice,
            language=result_1.language,
        )

    def synthesize_pair_batch(
        self,
        pairs: list[tuple[AudioRequest, AudioRequest]],
        output_dir: Path,
        merge_strategy: MergeStrategy = MergeStrategy.ONE_FILE_PER_INPUT,
        pause_ms: int = 500,
    ) -> list[AudioResult]:
        """Synthesize multiple pairs, optionally merging into one file."""
        if not pairs:
            return []

        output_dir.mkdir(parents=True, exist_ok=True)

        if merge_strategy == MergeStrategy.ONE_FILE_PER_INPUT:
            return self._pair_batch_separate(pairs, output_dir, pause_ms)
        segments = (
            (f"{pair[0].text}-{pair[1].text}", self._pair_synthesizer(pair, pause_ms))
            for pair in pairs
        )
        return self._merge_batch(segments, output_dir, pause_ms, kind="pairs")

    # -- Private helpers --------------------------------------------------

    def _synthesize_batch_separate(
        self,
        requests: list[AudioRequest],
        output_dir: Path,
    ) -> list[AudioResult]:
        results: list[AudioResult] = []
        for req in requests:
            filename = generate_filename(req.text)
            path = output_dir / filename
            results.append(self.synthesize(req, path))
        return results

    def _merge_batch(
        self,
        segments: Iterable[tuple[str, Callable[[Path], AudioResult]]],
        output_dir: Path,
        pause_ms: int,
        *,
        kind: Literal["batch", "pairs"],
    ) -> list[AudioResult]:
        paired = kind == "pairs"
        segment_prefix = "pair" if paired else "seg"
        results: list[AudioResult] = []
        texts: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            paths: list[Path] = []
            for i, (text, synthesize) in enumerate(segments):
                path = tmp_dir / f"{segment_prefix}_{i:04d}.mp3"
                results.append(synthesize(path))
                texts.append(text)
                paths.append(path)
            text = " | ".join(texts)
            output_path = output_dir / generate_filename(text, prefix=f"{kind}_")
            self._stitch(paths, output_path, pause_ms)

        candidates = results if paired else results[:1]
        provider_id = next(
            filter(None, (result.provider for result in candidates)), None
        )
        if provider_id is None:
            name = "merged pair synthesis" if paired else "merged synthesis"
            raise RuntimeError(f"Missing provider for {name} result")

        return [
            AudioResult(
                path=output_path,
                text=text,
                provider=provider_id,
                voice="mixed" if paired else results[0].voice or None,
            )
        ]

    def _pair_batch_separate(
        self,
        pairs: list[tuple[AudioRequest, AudioRequest]],
        output_dir: Path,
        pause_ms: int,
    ) -> list[AudioResult]:
        results: list[AudioResult] = []
        for pair in pairs:
            combined = f"{pair[0].text}_{pair[1].text}"
            out_path = output_dir / generate_filename(combined, prefix="pair_")
            results.append(self._pair_synthesizer(pair, pause_ms)(out_path))
        return results

    def _pair_synthesizer(
        self,
        pair: tuple[AudioRequest, AudioRequest],
        pause_ms: int,
    ) -> Callable[[Path], AudioResult]:
        first, second = pair
        return partial(self.synthesize_pair, first, second, pause_ms=pause_ms)
