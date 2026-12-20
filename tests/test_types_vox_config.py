"""Tests for punt_vox.core.types.vox_config: the config snapshot and store interface."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from punt_vox.core.repo_config import RepoConfig
from punt_vox.core.types.vox_config import CommandStore, VoxConfig

if TYPE_CHECKING:
    import pytest


def test_empty_fields_take_the_documented_defaults() -> None:
    cfg = VoxConfig.from_fields({}, repo_name=None, source="vox.local.md")
    assert (cfg.notify, cfg.speak, cfg.vibe_mode, cfg.log_level) == (
        "n",
        "y",
        "auto",
        "info",
    )
    assert cfg.vibe_nudge_turns == 0


def test_invalid_vibe_mode_warns_naming_its_source(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        cfg = VoxConfig.from_fields(
            {"vibe_mode": "loud"}, repo_name="vox", source="/repo/vox.local.md"
        )
    assert cfg.vibe_mode == "auto"
    assert cfg.repo_name == "vox"
    assert "/repo/vox.local.md" in caplog.text


def test_garbled_counts_and_levels_fall_back_quietly() -> None:
    cfg = VoxConfig.from_fields(
        {"vibe_nudge_turns": "-3", "log_level": "LOUD"}, repo_name=None, source="x"
    )
    assert cfg.vibe_nudge_turns == 0
    assert cfg.log_level == "info"


def test_repo_config_satisfies_the_command_store_interface() -> None:
    store: CommandStore = RepoConfig(strict=True)
    assert callable(store.read)
