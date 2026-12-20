"""The session-ID rule hook events and call_start share."""

from __future__ import annotations

import pytest

from punt_vox.core.hook_session_id import SessionId


def test_a_usable_id_is_returned_unchanged() -> None:
    assert SessionId(" abc-123 ").require("x") == " abc-123 "


def test_the_longest_usable_id_is_accepted() -> None:
    assert SessionId("x" * 256).require("x") == "x" * 256


@pytest.mark.parametrize("value", ["", "   ", "x" * 257, 7, None, ["a"]])
def test_an_unusable_id_is_refused_naming_where(value: object) -> None:
    with pytest.raises(ValueError, match="call_start requires a valid session_id"):
        SessionId(value).require("call_start")
