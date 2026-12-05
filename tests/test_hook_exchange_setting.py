"""The ``call_exchanges`` setting: how many exchanges a session call is given."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from punt_vox.config import ConfigStore
from punt_vox.voxd.hook_exchange_setting import ExchangeSetting

if TYPE_CHECKING:
    from pathlib import Path


def _read(tmp_path: Path, value: str | None) -> int:
    store = ConfigStore(tmp_path)
    if value is not None:
        store.write_field("call_exchanges", value)
    return ExchangeSetting.read(store)


def test_the_default_is_ten_when_the_setting_is_absent(tmp_path: Path) -> None:
    assert _read(tmp_path, None) == 10


@pytest.mark.parametrize(("value", "limit"), [("5", 5), ("0", 0), ("100", 100)])
def test_a_number_in_range_is_the_window(
    tmp_path: Path, value: str, limit: int
) -> None:
    assert _read(tmp_path, value) == limit


@pytest.mark.parametrize("value", ["many", "-1", "101", "2.5", "²", "٣"])
def test_a_value_that_is_not_a_window_size_keeps_the_default_and_says_so(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, value: str
) -> None:
    with caplog.at_level(logging.WARNING):
        assert _read(tmp_path, value) == 10
    assert "call_exchanges" in caplog.text
    assert repr(value) in caplog.text
