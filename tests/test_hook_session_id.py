"""The session-ID rule hook events and call_start share."""

from __future__ import annotations

import pytest

from punt_vox.core.hook_session_id import require_session_id


def test_a_usable_id_is_returned_unchanged() -> None:
    assert require_session_id(" abc-123 ", "x") == " abc-123 "


def test_the_longest_usable_id_is_accepted() -> None:
    assert require_session_id("x" * 256, "x") == "x" * 256


@pytest.mark.parametrize("value", ["", "   ", "x" * 257, 7, None, ["a"]])
def test_an_unusable_id_is_refused_naming_where(value: object) -> None:
    with pytest.raises(ValueError, match="call_start requires a valid session_id"):
        require_session_id(value, "call_start")
