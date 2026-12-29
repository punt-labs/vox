"""Shared fixtures of the tests that measure real sound."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def socket() -> Iterator[Path]:
    """Return a path short enough for a Unix socket, which ``tmp_path`` may not be."""
    with tempfile.TemporaryDirectory(prefix="mpv-") as directory:
        yield Path(directory) / "s"
