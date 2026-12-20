"""Tests for punt_vox.core.music_directory -- the platform music directory."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from punt_vox.core.music_directory import MusicDirectory

if TYPE_CHECKING:
    from pathlib import Path

_HOME = "punt_vox.core.music_directory.Path.home"
_PLATFORM = "punt_vox.core.music_directory.sys.platform"


class TestXdgSetting:
    def test_parses_music_dir(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Musik"\n')
        with patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.xdg_setting()
        assert result == tmp_path / "Musik"

    def test_returns_none_when_file_missing(self, tmp_path: Path) -> None:
        with patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.xdg_setting()
        assert result is None

    def test_returns_none_when_key_missing(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_DESKTOP_DIR="$HOME/Desktop"\n')
        with patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.xdg_setting()
        assert result is None

    def test_expands_home(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Music"\n')
        with patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.xdg_setting()
        assert result == tmp_path / "Music"


class TestResolve:
    def test_linux_with_xdg(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Musik"\n')
        with patch(_PLATFORM, "linux"), patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.resolve()
        assert result == tmp_path / "Musik"

    def test_linux_fallback(self, tmp_path: Path) -> None:
        with patch(_PLATFORM, "linux"), patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.resolve()
        assert result == tmp_path / "Music"

    def test_linux_fallback_with_non_utf8_xdg_file(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_bytes(b'# Invalid UTF-8: \xff\nXDG_MUSIC_DIR="$HOME/Musik"\n')
        with patch(_PLATFORM, "linux"), patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.resolve()
        assert result == tmp_path / "Music"

    def test_macos_ignores_an_xdg_file(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Musik"\n')
        with patch(_PLATFORM, "darwin"), patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.resolve()
        assert result == tmp_path / "Music"

    def test_windows(self, tmp_path: Path) -> None:
        with patch(_PLATFORM, "win32"), patch(_HOME, return_value=tmp_path):
            result = MusicDirectory.resolve()
        assert result == tmp_path / "Music"
