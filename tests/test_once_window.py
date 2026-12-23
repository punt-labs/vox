"""OnceWindow: one caller's opt-in speech dedup question."""

from __future__ import annotations

import hashlib
import logging

import pytest

from punt_vox.daemon.dedup.once_window import OnceWindow


@pytest.mark.parametrize("ttl", [0, -1, -0.5])
def test_a_window_must_be_positive(ttl: float) -> None:
    with pytest.raises(ValueError, match="ttl_seconds must be positive"):
        OnceWindow("text", ttl)


def test_a_window_above_the_cap_is_clamped_with_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        window = OnceWindow("text", OnceWindow.MAX_TTL_SECONDS + 1)
    assert window.ttl_seconds == OnceWindow.MAX_TTL_SECONDS
    assert "clamping" in caplog.text


def test_a_window_within_the_cap_is_kept() -> None:
    assert OnceWindow("text", 60).ttl_seconds == 60


def test_the_key_is_the_text_alone() -> None:
    expected = hashlib.md5(b"hello", usedforsecurity=False).hexdigest()
    assert OnceWindow("hello", 10).key == expected
    assert OnceWindow("hello", 600).key == expected
    assert OnceWindow("goodbye", 10).key != expected
