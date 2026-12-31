"""The requirement ``make install`` adds is the one the lock pins, in either form."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tools.locked_requirement import locked_requirement

_COMMIT = "punt-lux @ git+https://github.com/punt-labs/lux@1c576cac"
_PUBLISHED = "punt-lux==0.42.0"


@pytest.mark.parametrize("pinned", [_COMMIT, _PUBLISHED])
def test_the_line_of_the_named_package_is_returned(
    monkeypatch: pytest.MonkeyPatch, pinned: str
) -> None:
    export = f"idna==3.18\npunt-lux-client==0.41.0\n{pinned}\npunt-observe==0.1.1\n"
    monkeypatch.setattr(
        "tools.locked_requirement.subprocess.check_output",
        MagicMock(return_value=export),
    )

    assert locked_requirement("punt-lux") == pinned


def test_a_package_the_lock_does_not_have_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "tools.locked_requirement.subprocess.check_output",
        MagicMock(return_value="punt-lux-client==0.41.0\n"),
    )

    with pytest.raises(LookupError, match="punt-lux"):
        locked_requirement("punt-lux")
