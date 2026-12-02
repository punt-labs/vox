"""Fixtures shared by the call_e2e modules."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from .test_call_e2e import _daemon_env

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def voxd_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Return a daemon environment rooted at ``tmp_path`` with no mic needed."""
    return _daemon_env(tmp_path, monkeypatch)
