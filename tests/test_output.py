"""Tests for punt_vox.daemon.output."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from punt_vox.core.types.provider_protocols import AudioRequest
from punt_vox.daemon.output import OutputResolver, default_output_dir


class TestDefaultOutputDir:
    def test_returns_env_var_when_set(self, tmp_path: Path) -> None:
        custom = str(tmp_path / "custom-audio")
        with patch.dict("os.environ", {"VOX_OUTPUT_DIR": custom}):
            result = default_output_dir()
        assert result == Path(custom)

    def test_falls_back_to_music_vox(self, tmp_path: Path) -> None:
        music = tmp_path / "Music"
        with (
            patch.dict("os.environ", {}, clear=False),
            patch(
                "punt_vox.core.music_directory.MusicDirectory.resolve",
                return_value=music,
            ),
        ):
            import os

            os.environ.pop("VOX_OUTPUT_DIR", None)
            result = default_output_dir()
        assert result == music / "vox"


class TestResolveOutputPath:
    def test_uses_explicit_output_path(self, tmp_path: Path) -> None:
        explicit = tmp_path / "explicit.mp3"
        request = AudioRequest(
            text="hello",
            voice="joanna",
            metadata={"output_path": str(explicit)},
        )
        result = OutputResolver.resolve(request)
        assert result == explicit

    def test_uses_output_dir_from_metadata(self, tmp_path: Path) -> None:
        request = AudioRequest(
            text="hello",
            voice="joanna",
            metadata={"output_dir": str(tmp_path)},
        )
        result = OutputResolver.resolve(request)
        assert result.parent == tmp_path

    def test_falls_back_to_default_output_dir(self, tmp_path: Path) -> None:
        with patch(
            "punt_vox.daemon.output.default_output_dir", return_value=tmp_path / "audio"
        ):
            request = AudioRequest(text="hello", voice="joanna")
            result = OutputResolver.resolve(request)
        assert result.parent == tmp_path / "audio"
