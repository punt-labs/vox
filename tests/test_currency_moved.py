"""A trailing sign moves only where the renderer then speaks it."""

from __future__ import annotations

import pytest

from punt_vox.daemon.speech._currency_moved import (
    _render_cached,
    _renderings,
    move_trailing_signs,
)

_NO_TAGS = r"(?!)"


@pytest.mark.parametrize(
    ("prose", "expected"),
    [
        ("pay 5€ now", "pay €5 now"),
        ("5€—2€", "€5—€2"),
        ("5-10€—20€", "5-10€—20€"),
        ("20€—$TBD—2€", "20€—$TBD—2€"),
        ("x—(/tmp/price)—5€", "x—(/tmp/price)—5€"),
        ("ok 5-10€—20€ and 7€", "ok 5-10€—20€ and €7"),
    ],
)
def test_signs_move_unless_the_renderer_would_leave_them_unspoken(
    prose: str, expected: str
) -> None:
    assert move_trailing_signs(prose, _NO_TAGS) == expected


def test_a_long_word_is_rendered_without_being_cached() -> None:
    word = "x—5€ " + "y" * 300
    before = _render_cached.cache_info().currsize
    _renderings(word, _NO_TAGS)
    assert _render_cached.cache_info().currsize == before


def test_a_short_word_is_cached() -> None:
    word = "unique—5€ cache probe"
    _renderings(word, _NO_TAGS)
    before = _render_cached.cache_info().hits
    _renderings(word, _NO_TAGS)
    assert _render_cached.cache_info().hits == before + 1
