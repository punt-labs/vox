"""The music code describes creation and playback, not the retired fill model."""

from __future__ import annotations

from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[2] / "src" / "punt_vox"
_MUSIC_SOURCES = sorted(
    [
        *(_SRC / "voxd" / "programs").rglob("*.py"),
        *(_SRC / "voxd" / "music_player").rglob("*.py"),
        _SRC / "music_hint.py",
        _SRC / "vibe_command.py",
        _SRC / "server_music_tool.py",
        _SRC / "cli_music.py",
    ]
)

# Words that name the deleted state machine: a background fill, a generate
# Program with its modes, a re-pooled pool. Code that still says them
# describes behaviour the daemon no longer has.
_RETIRED = (
    "the fill",
    "fill loop",
    "background fill",
    "cancel the fill",
    "re-pool",
    "Program.rotate",
    "generating_first",
    "SwitchProgram",
    "the Z Selection",
    "literal fallback",
)


@pytest.mark.parametrize("path", _MUSIC_SOURCES, ids=lambda p: p.name)
def test_no_retired_model_words(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert [word for word in _RETIRED if word in text] == []
