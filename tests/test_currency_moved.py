"""MovedSigns moves a sign only where the renderer then speaks it."""

from __future__ import annotations

import pytest

from punt_vox._currency_moved import MovedSigns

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
    assert MovedSigns(prose, _NO_TAGS).text() == expected
