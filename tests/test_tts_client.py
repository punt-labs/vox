"""Tests for punt_vox.daemon.tts_client."""

from __future__ import annotations

import io
import shutil
import struct
from itertools import pairwise
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from _host_tools import FFMPEG
from pydub import AudioSegment

from punt_vox.core.types.provider_protocols import (
    AudioProviderId,
    AudioRequest,
    AudioResult,
    MergeStrategy,
    generate_filename,
)
from punt_vox.daemon._audio import stitch_audio
from punt_vox.daemon.providers.elevenlabs import ElevenLabsProvider
from punt_vox.daemon.tts_client import TTSClient

TRAILING_SILENCE_MS = 150


class TestTTSClientSynthesize:
    def test_synthesize_creates_file(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna", rate=75)
        out = tmp_output_dir / "test.mp3"

        result = tts_client.synthesize(request, out)

        assert result.path == out
        assert out.exists()
        assert out.stat().st_size > 0

    def test_synthesize_uses_ssml(
        self,
        mock_boto_client: MagicMock,
        tts_client: TTSClient,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="Hallo", voice="hans", rate=60)
        out = tmp_output_dir / "hallo.mp3"

        tts_client.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert call_kwargs["TextType"] == "ssml"
        assert '<prosody rate="60%">' in call_kwargs["Text"]
        assert "Hallo" in call_kwargs["Text"]

    def test_synthesize_passes_voice_params(
        self,
        mock_boto_client: MagicMock,
        tts_client: TTSClient,
        tmp_output_dir: Path,
    ) -> None:
        request = AudioRequest(text="Привет", voice="tatyana")
        out = tmp_output_dir / "privet.mp3"

        tts_client.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert call_kwargs["VoiceId"] == "Tatyana"
        assert call_kwargs["LanguageCode"] == "ru-RU"
        assert call_kwargs["Engine"] == "standard"

    def test_synthesize_creates_parent_dirs(
        self, tts_client: TTSClient, tmp_path: Path
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna")
        out = tmp_path / "nested" / "dir" / "test.mp3"

        result = tts_client.synthesize(request, out)

        assert result.path.exists()

    def test_synthesize_result_metadata(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        request = AudioRequest(text="안녕하세요", voice="seoyeon")
        out = tmp_output_dir / "korean.mp3"

        result = tts_client.synthesize(request, out)

        assert result.text == "안녕하세요"
        assert result.voice == "Seoyeon"


class TestTTSClientSynthesizeBatch:
    def test_empty_batch_returns_empty(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        results = tts_client.synthesize_batch([], tmp_output_dir)
        assert results == []

    def test_batch_separate_creates_files(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        requests = [
            AudioRequest(text="hello", voice="joanna"),
            AudioRequest(text="world", voice="joanna"),
        ]

        results = tts_client.synthesize_batch(
            requests, tmp_output_dir, MergeStrategy.ONE_FILE_PER_INPUT
        )

        assert len(results) == 2
        for r in results:
            assert r.path.exists()

    def test_batch_separate_distinct_files(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        requests = [
            AudioRequest(text="hello", voice="joanna"),
            AudioRequest(text="world", voice="joanna"),
        ]

        results = tts_client.synthesize_batch(
            requests, tmp_output_dir, MergeStrategy.ONE_FILE_PER_INPUT
        )

        paths = {r.path for r in results}
        assert len(paths) == 2

    def test_batch_merged_creates_single_file(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        requests = [
            AudioRequest(text="hello", voice="joanna"),
            AudioRequest(text="world", voice="joanna"),
        ]

        results = tts_client.synthesize_batch(
            requests, tmp_output_dir, MergeStrategy.ONE_FILE_PER_BATCH, 300
        )

        assert len(results) == 1
        assert results[0].path.exists()

    def test_batch_merged_result_metadata(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        requests = [
            AudioRequest(text="hello", voice="joanna"),
            AudioRequest(text="world", voice="hans"),
        ]

        results = tts_client.synthesize_batch(
            requests, tmp_output_dir, MergeStrategy.ONE_FILE_PER_BATCH
        )

        assert results == [
            AudioResult(
                path=tmp_output_dir / generate_filename("hello | world", "batch_"),
                text="hello | world",
                provider=AudioProviderId.polly,
                voice="Joanna",
            )
        ]


class TestTTSClientSynthesizePair:
    def test_pair_creates_file(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        req1 = AudioRequest(text="strong", voice="joanna")
        req2 = AudioRequest(text="stark", voice="hans")
        out = tmp_output_dir / "pair.mp3"

        result = tts_client.synthesize_pair(req1, req2, out, 500)

        assert result.path == out
        assert result.path.exists()

    def test_pair_result_contains_both_texts(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        req1 = AudioRequest(text="strong", voice="joanna")
        req2 = AudioRequest(text="stark", voice="hans")
        out = tmp_output_dir / "pair.mp3"

        result = tts_client.synthesize_pair(req1, req2, out)

        assert result.text == "strong | stark"

    def test_pair_calls_provider_twice(
        self,
        mock_boto_client: MagicMock,
        tts_client: TTSClient,
        tmp_output_dir: Path,
    ) -> None:
        req1 = AudioRequest(text="strong", voice="joanna")
        req2 = AudioRequest(text="stark", voice="hans")
        out = tmp_output_dir / "pair.mp3"

        tts_client.synthesize_pair(req1, req2, out)

        assert mock_boto_client.synthesize_speech.call_count == 2


class TestTTSClientSynthesizePairBatch:
    def test_empty_batch_returns_empty(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        results = tts_client.synthesize_pair_batch([], tmp_output_dir)
        assert results == []

    def test_pair_batch_separate(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        pairs = [
            (
                AudioRequest(text="strong", voice="joanna"),
                AudioRequest(text="stark", voice="hans"),
            ),
            (
                AudioRequest(text="house", voice="joanna"),
                AudioRequest(text="Haus", voice="hans"),
            ),
        ]

        results = tts_client.synthesize_pair_batch(
            pairs, tmp_output_dir, MergeStrategy.ONE_FILE_PER_INPUT, 500
        )

        assert len(results) == 2
        for r in results:
            assert r.path.exists()

    def test_pair_batch_merged(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        pairs = [
            (
                AudioRequest(text="strong", voice="joanna"),
                AudioRequest(text="stark", voice="hans"),
            ),
            (
                AudioRequest(text="house", voice="joanna"),
                AudioRequest(text="Haus", voice="hans"),
            ),
        ]

        results = tts_client.synthesize_pair_batch(
            pairs, tmp_output_dir, MergeStrategy.ONE_FILE_PER_BATCH, 500
        )

        text = "strong-stark | house-Haus"
        assert results == [
            AudioResult(
                path=tmp_output_dir / generate_filename(text, "pairs_"),
                text=text,
                provider=AudioProviderId.polly,
                voice="mixed",
            )
        ]
        assert results[0].path.exists()


class TestStitchAudio:
    def _write_fake_mp3(
        self, path: Path, source: str = "anullsrc=r=22050:cl=mono"
    ) -> None:
        """Write a short MP3 using ffmpeg."""
        import subprocess

        subprocess.run(
            [
                FFMPEG,
                "-y",
                "-f",
                "lavfi",
                "-i",
                source,
                "-t",
                "0.1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "32k",
                str(path),
            ],
            capture_output=True,
            check=True,
        )

    def test_stitch_two_segments(self, tmp_path: Path) -> None:
        seg1 = tmp_path / "a.mp3"
        seg2 = tmp_path / "b.mp3"
        self._write_fake_mp3(seg1)
        self._write_fake_mp3(seg2)
        out = tmp_path / "stitched.mp3"

        stitch_audio([seg1, seg2], out, pause_ms=200)

        assert out.exists()
        assert out.stat().st_size > seg1.stat().st_size

    @pytest.mark.parametrize("mode", ["synthesize", "stitch"])
    def test_final_audio_fades_into_silence(self, tmp_path: Path, mode: str) -> None:
        source = tmp_path / "source.mp3"
        self._write_fake_mp3(source, "sine=frequency=313:sample_rate=44100")
        before = AudioSegment.from_mp3(source)
        out = tmp_path / "out.mp3"

        if mode == "synthesize":

            def synthesize(request: AudioRequest, path: Path) -> AudioResult:
                shutil.copyfile(source, path)
                return AudioResult(
                    path=path, text=request.text, provider=AudioProviderId.elevenlabs
                )

            provider = MagicMock()
            provider.synthesize.side_effect = synthesize
            TTSClient(provider, stitch_audio).synthesize(AudioRequest(text="test"), out)
        else:
            stitch_audio([source], out)

        after = AudioSegment.from_mp3(out)
        junction = len(before.raw_data)
        start = junction - (before.frame_rate * 25 // 1000) * before.sample_width
        end = junction + (before.frame_rate * 5 // 1000) * before.sample_width
        window = after.raw_data[start:end]
        samples = [value for (value,) in struct.iter_unpack("<h", window)]
        assert max(abs(b - a) for a, b in pairwise(samples)) < 200
        assert len(after) == len(before) + TRAILING_SILENCE_MS
        assert not any(after[-100:].raw_data)

    def test_stitch_preserves_mixed_format_output_with_linear_copy_work(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        low = tmp_path / "low.mp3"
        high = tmp_path / "high.mp3"
        self._write_fake_mp3(low, "sine=frequency=440:sample_rate=8000")
        self._write_fake_mp3(high, "sine=frequency=880:sample_rate=44100")
        segments = [low] * 8 + [high, low]
        pause = AudioSegment.silent(duration=73)
        expected = AudioSegment.from_mp3(low)
        for path in segments[1:]:
            expected = expected + pause + AudioSegment.from_mp3(path)
        tail = AudioSegment.silent(
            duration=TRAILING_SILENCE_MS, frame_rate=expected.frame_rate
        )
        expected = expected.fade_out(20) + tail
        reference = io.BytesIO()
        expected.export(reference, format="mp3")

        copied_ms = 0
        add = AudioSegment.__add__

        def count_add(left: AudioSegment, right: AudioSegment) -> AudioSegment:
            nonlocal copied_ms
            copied_ms += len(left) + len(right)
            return add(left, right)

        monkeypatch.setattr(AudioSegment, "__add__", count_add)
        out = tmp_path / "stitched.mp3"
        stitch_audio(segments, out, pause_ms=73)

        assert out.read_bytes() == reference.getvalue()
        assert copied_ms <= 2 * len(expected)

    def test_stitch_single_segment(self, tmp_path: Path) -> None:
        seg = tmp_path / "a.mp3"
        self._write_fake_mp3(seg)
        out = tmp_path / "stitched.mp3"

        stitch_audio([seg], out, pause_ms=0)

        assert out.exists()

    @pytest.mark.parametrize(("count", "logged"), [(1, []), (2, [2])])
    def test_only_a_real_join_is_logged(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        count: int,
        logged: list[int],
    ) -> None:
        seg = tmp_path / "seg.mp3"
        AudioSegment.silent(duration=200).export(str(seg), format="mp3")
        out = tmp_path / "stitched.mp3"

        name = "punt_vox.daemon._audio"
        with caplog.at_level("INFO", logger=name):
            stitch_audio([seg] * count, out)

        # pydub logs too when another test has left its logger at DEBUG.
        ours = [r.args for r in caplog.records if r.name == name]
        assert [args[0] for args in ours if isinstance(args, tuple)] == logged

    def test_stitch_empty_raises(self, tmp_path: Path) -> None:
        out = tmp_path / "stitched.mp3"
        with pytest.raises(ValueError, match="must not be empty"):
            stitch_audio([], out)

    def test_stitch_missing_file_raises(self, tmp_path: Path) -> None:
        out = tmp_path / "stitched.mp3"
        missing = tmp_path / "nonexistent.mp3"
        with pytest.raises(FileNotFoundError, match=r"nonexistent\.mp3"):
            stitch_audio([missing], out)

    def test_stitch_creates_parent_dirs(self, tmp_path: Path) -> None:
        seg = tmp_path / "a.mp3"
        self._write_fake_mp3(seg)
        out = tmp_path / "nested" / "dir" / "stitched.mp3"

        stitch_audio([seg], out)

        assert out.exists()

    def test_stitch_appends_trailing_silence(self, tmp_path: Path) -> None:
        seg = tmp_path / "a.mp3"
        self._write_fake_mp3(seg)
        original_audio = AudioSegment.from_mp3(str(seg))
        original_ms = len(original_audio)

        out = tmp_path / "stitched.mp3"
        stitch_audio([seg], out, pause_ms=0)

        stitched = AudioSegment.from_mp3(str(out))
        stitched_ms = len(stitched)
        # Stitched file should be longer by ~TRAILING_SILENCE_MS.
        # Allow 50ms tolerance for MP3 frame alignment.
        assert stitched_ms >= original_ms + TRAILING_SILENCE_MS - 50


class TestTrailingSilence:
    """Verify that synthesize() pads the output file with trailing silence."""

    def test_synthesize_pads_output(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        request = AudioRequest(text="hello", voice="joanna", rate=75)
        out = tmp_output_dir / "test.mp3"

        tts_client.synthesize(request, out)

        # Read the file back — it should have trailing silence beyond
        # the raw 50ms silence the mock provider writes.
        audio = AudioSegment.from_mp3(str(out))
        duration_ms = len(audio)
        assert duration_ms >= TRAILING_SILENCE_MS

    def test_batch_separate_pads_each_file(
        self, tts_client: TTSClient, tmp_output_dir: Path
    ) -> None:
        requests = [
            AudioRequest(text="hello", voice="joanna"),
            AudioRequest(text="world", voice="joanna"),
        ]

        results = tts_client.synthesize_batch(
            requests, tmp_output_dir, MergeStrategy.ONE_FILE_PER_INPUT
        )

        for r in results:
            audio = AudioSegment.from_mp3(str(r.path))
            duration_ms = len(audio)
            assert duration_ms >= TRAILING_SILENCE_MS

    def _make_mp3_bytes(self, duration_ms: int = 50) -> bytes:
        silence = AudioSegment.silent(duration=duration_ms)
        buf = io.BytesIO()
        silence.export(buf, format="mp3")
        return buf.getvalue()


class TestVibeTagStripping:
    """Verify that providers strip vibe tags before synthesis."""

    def test_polly_strips_vibe_tags(
        self,
        mock_boto_client: MagicMock,
        tts_client: TTSClient,
        tmp_output_dir: Path,
    ) -> None:
        """Polly should never see bracketed vibe tags in the SSML text."""
        request = AudioRequest(text="[serious] Hello world", voice="joanna")
        out = tmp_output_dir / "stripped.mp3"

        result = tts_client.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert "[serious]" not in call_kwargs["Text"]
        assert "Hello world" in call_kwargs["Text"]
        assert result.text == "Hello world"

    def test_polly_preserves_non_tag_brackets(
        self,
        mock_boto_client: MagicMock,
        tts_client: TTSClient,
        tmp_output_dir: Path,
    ) -> None:
        """Brackets with uppercase or numbers should survive stripping."""
        request = AudioRequest(text="See [Figure 1] for details", voice="joanna")
        out = tmp_output_dir / "preserved.mp3"

        result = tts_client.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert "[Figure 1]" in call_kwargs["Text"]
        assert result.text == "See [Figure 1] for details"

    def test_elevenlabs_v3_preserves_tags(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        """ElevenLabs eleven_v3 preserves tags — the model interprets them."""
        provider = ElevenLabsProvider(model="eleven_v3", client=mock_elevenlabs_client)
        client = TTSClient(provider, stitch_audio)
        request = AudioRequest(text="[serious] Hello world", voice="matilda")
        out = tmp_output_dir / "kept.mp3"

        result = client.synthesize(request, out)

        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        assert call_kwargs["text"] == "[serious] Hello world"
        assert result.text == "[serious] Hello world"

    def test_elevenlabs_flash_strips_tags(
        self,
        mock_elevenlabs_client: MagicMock,
        tmp_output_dir: Path,
    ) -> None:
        """ElevenLabs non-v3 models should strip expressive tags."""
        provider = ElevenLabsProvider(
            model="eleven_flash_v2_5", client=mock_elevenlabs_client
        )
        client = TTSClient(provider, stitch_audio)
        request = AudioRequest(text="[warm] Hello world", voice="matilda")
        out = tmp_output_dir / "stripped.mp3"

        result = client.synthesize(request, out)

        call_kwargs = mock_elevenlabs_client.text_to_speech.stream.call_args.kwargs
        assert "[warm]" not in call_kwargs["text"]
        assert "Hello world" in call_kwargs["text"]
        assert result.text == "Hello world"

    def test_polly_strips_multiple_tags(
        self,
        mock_boto_client: MagicMock,
        tts_client: TTSClient,
        tmp_output_dir: Path,
    ) -> None:
        """Multiple vibe tags at various positions should all be stripped."""
        request = AudioRequest(
            text="[warm] Start [excited] middle [calm] end",
            voice="joanna",
        )
        out = tmp_output_dir / "multi.mp3"

        result = tts_client.synthesize(request, out)

        call_kwargs = mock_boto_client.synthesize_speech.call_args.kwargs
        assert "[warm]" not in call_kwargs["Text"]
        assert "[excited]" not in call_kwargs["Text"]
        assert "[calm]" not in call_kwargs["Text"]
        assert "Start" in call_kwargs["Text"]
        assert "middle" in call_kwargs["Text"]
        assert "end" in call_kwargs["Text"]
        assert result.text == "Start middle end"
