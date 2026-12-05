"""The daemon sizes the hook store's exchange window from the global config."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from punt_vox.config import ConfigStore
from punt_vox.voxd.hook_context_store import HookContextStore
from punt_vox.voxd.playback import PlaybackQueue
from punt_vox.voxd.workers import context
from punt_vox.voxd.workers.wiring import WorkerSubsystem

if TYPE_CHECKING:
    import pytest


def _window_given_to_the_store(monkeypatch: pytest.MonkeyPatch) -> int:
    made: list[int] = []

    def recording(*, exchanges: int) -> HookContextStore:
        made.append(exchanges)
        return HookContextStore(exchanges=exchanges)

    monkeypatch.setattr(context, "HookContextStore", recording)
    with patch.object(WorkerSubsystem, "recover", side_effect=RuntimeError("stop")):
        context.WorkerContext.handlers(PlaybackQueue())
    (limit,) = made
    return limit


def test_the_call_exchanges_setting_sizes_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ConfigStore(ConfigStore.global_dir()).write_field("call_exchanges", "3")
    assert _window_given_to_the_store(monkeypatch) == 3


def test_the_window_is_ten_without_the_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _window_given_to_the_store(monkeypatch) == 10
