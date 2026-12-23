"""The music code describes creation and playback, not the retired fill model."""

from __future__ import annotations

from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[2] / "src" / "punt_vox"
_MUSIC_SOURCES = sorted(
    [
        *(_SRC / "daemon" / "programs").rglob("*.py"),
        *(_SRC / "daemon" / "music_player").rglob("*.py"),
        _SRC / "mcp" / "music_hint.py",
        _SRC / "mcp" / "vibe_command.py",
        _SRC / "mcp" / "music_tool.py",
        _SRC / "cli" / "music.py",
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


@pytest.mark.parametrize("package", ["programs", "music_player"])
def test_music_package_is_scanned(package: str) -> None:
    # A stale directory makes rglob yield nothing and the scan pass vacuously.
    root = _SRC / "daemon" / package
    assert any(path.is_relative_to(root) for path in _MUSIC_SOURCES)


@pytest.mark.parametrize("path", _MUSIC_SOURCES, ids=lambda p: p.name)
def test_no_retired_model_words(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert [word for word in _RETIRED if word in text] == []
