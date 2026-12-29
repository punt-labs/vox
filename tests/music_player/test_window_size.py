"""Tests for ``WindowSize`` -- the pixels lux's margins leave in the window."""

from __future__ import annotations

import pytest

from punt_vox.daemon.music_player.window_size import WINDOW_WIDTH, WindowSize


@pytest.mark.parametrize(
    ("text_scale", "width", "room"),
    [
        (1.0, WINDOW_WIDTH, 662),
        (2.0, WINDOW_WIDTH, 636),
        (1.0, 400, 374),
        (1.0, 246, 220),
        (1.0, 245, 220),
        (2.0, 245, 220),
    ],
)
def test_the_margins_grow_with_the_text_and_the_controls_keep_their_least_room(
    text_scale: float, width: int, room: int
) -> None:
    assert WindowSize(text_scale, width).room == room
