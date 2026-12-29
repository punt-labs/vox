"""Tests for ``WindowLook`` -- every colour of the window, in lux's two themes."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import astuple
from typing import TYPE_CHECKING, Final

import pytest

from punt_vox.core.types.programs.playback_position import PlaybackPosition
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.daemon.music_player.parts_store import PartsState
from punt_vox.daemon.music_player.player_view import (
    PlayerMode,
    PlayerView,
    PlayingSource,
)
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.window_look import PALETTES, WindowLook
from punt_vox.daemon.programs.track_details import TrackDetails

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_lux.wire.operations import ThemeName

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]

_COLOR: Final = re.compile("#[0-9A-Fa-f]{6,8}")
_TRANSPARENT: Final = "#00000000"
_THEMES: Final[tuple[ThemeName, ...]] = ("dark", "light")
# What lux paints behind a tiled window, a floating one and every other row of a table.
# Its own palette cannot be imported without the graphics library of the display.
_BACKGROUNDS: Final = {
    "dark": ("#161616", "#1F1F1F", "#1A1A1A"),
    "light": ("#FFFFFF", "#FFFFFF", "#FAFAFA"),
}


def _brightness(color: str) -> float:
    """Return the relative luminance that WCAG 2 defines."""
    parts = [byte / 255 for byte in bytes.fromhex(color.removeprefix("#"))]
    red, green, blue = (
        part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
        for part in parts
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(one: str, other: str) -> float:
    dark, bright = sorted(map(_brightness, (one, other)))
    return (bright + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("theme", _THEMES)
def test_every_text_can_be_read(theme: ThemeName) -> None:
    palette = PALETTES[theme]
    pairs = [
        (text, background)
        for text in (palette.name, palette.detail)
        for background in _BACKGROUNDS[theme]
    ]
    pairs.append((palette.current_text, palette.current_row))
    assert min(_contrast(*pair) for pair in pairs) >= 4.5


@pytest.mark.parametrize("theme", _THEMES)
def test_every_working_control_can_be_seen(theme: ThemeName) -> None:
    palette = PALETTES[theme]
    pairs = [(palette.ink, background) for background in _BACKGROUNDS[theme]]
    pairs.append((palette.sign, palette.ink))
    assert min(_contrast(*pair) for pair in pairs) >= 3


def _colors(value: object) -> Iterator[str]:
    """Yield every colour anywhere in a scene."""
    if isinstance(value, Mapping):
        for part in value.values():
            yield from _colors(part)
    elif isinstance(value, list | tuple):
        for part in value:
            yield from _colors(part)
    elif isinstance(value, str) and _COLOR.fullmatch(value):
        yield value


@pytest.mark.parametrize("theme", _THEMES)
@pytest.mark.parametrize("plays", [False, True])
def test_a_scene_has_the_colours_of_its_theme_and_no_others(
    theme: ThemeName, plays: bool, album_of: AlbumFactory
) -> None:
    album = album_of("aa11bb", name="Night Drive")
    source = PlayingSource("night-drive", "Night Drive", album.id)
    position = PlaybackPosition(60_000, 180_000, advancing=False, measured_at=0)
    playing = PlayerView(
        PlayerMode.PAUSED, source, NowPlaying(index=1, of=3), position=position
    )
    track = TrackDetails("Dreamwave", duration_ms=180_000)
    scene = AlbumListScene(
        (album,), playing if plays else PlayerView.idle(), (track,), PartsState.READ
    )
    palette = PALETTES[theme]

    shown = set(_colors(scene.render_request(WindowLook(palette=palette)).elements))

    assert shown <= {*astuple(palette), _TRANSPARENT}
    assert {palette.name, palette.detail} <= shown
    if plays:
        assert {palette.ink, palette.sign, palette.rest} <= shown
        assert {palette.current_text, palette.current_row} <= shown
    else:
        assert {palette.off, palette.off_square, palette.off_sign} <= shown
