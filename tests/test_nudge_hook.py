"""Tests for the auto-vibe nudge hook (plugins/claude_code/nudge_hook.py)."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from punt_vox.core.config import ConfigStore
from punt_vox.core.types.vox_config import VoxConfig
from punt_vox.plugins.claude_code.nudge_hook import NudgeHook
from punt_vox.plugins.claude_code.vibe_nudge import (
    DEFAULT_THRESHOLD,
    VIBE_NUDGE_REMINDER,
)


def _redirect_trace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the default sink at a temp ``logs`` dir and return its file.

    ``NudgeHook`` resolves ``VibeTraceLog.default()`` -- ``log_dir() /
    "vibe-trace.log"`` -- and production ``log_dir()`` is ``<state>/logs``, so
    the redirect targets ``tmp/logs`` to mirror the real on-disk path a human
    greps, matching the autouse ``hermetic_vibe_trace`` fixture. ``record``
    creates the ``logs`` dir itself, so this need not pre-make it.
    """
    logs = tmp_path / "logs"
    monkeypatch.setattr("punt_vox.core.vibe_trace.log_dir", lambda: logs)
    return logs / "vibe-trace.log"


def _config(*, mode: str, turns: int, notify: str = "y", speak: str = "y") -> VoxConfig:
    return VoxConfig(
        notify=notify,
        speak=speak,
        vibe_mode=mode,
        voice=None,
        provider=None,
        model=None,
        vibe=None,
        vibe_tags=None,
        vibe_nudge_turns=turns,
    )


class TestNudgeHook:
    """The nudge fires on the Nth auto prompt and emits the [vibe-trace] event."""

    def test_fires_and_traces_on_threshold(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _redirect_trace(monkeypatch, tmp_path)
        config = _config(mode="auto", turns=DEFAULT_THRESHOLD - 1)
        result = NudgeHook(tmp_path).run(config)
        assert result is not None
        envelope = result["hookSpecificOutput"]
        assert isinstance(envelope, dict)
        assert envelope["additionalContext"] == VIBE_NUDGE_REMINDER
        assert ConfigStore(tmp_path).read().vibe_nudge_turns == 0
        lines = log.read_text(encoding="utf-8").splitlines()
        assert any(
            line.startswith("[vibe-trace] nudge fired") and "mode=auto" in line
            for line in lines
        )

    def test_silent_below_threshold_emits_no_trace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _redirect_trace(monkeypatch, tmp_path)
        config = _config(mode="auto", turns=0)
        assert NudgeHook(tmp_path).run(config) is None
        assert not log.exists()
        assert ConfigStore(tmp_path).read().vibe_nudge_turns == 1

    @pytest.mark.parametrize(
        ("notify", "speak"), [("n", "y"), ("y", "n"), ("n", "n")], ids=str
    )
    def test_muted_session_stays_silent_and_writes_nothing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        notify: str,
        speak: str,
    ) -> None:
        # The mood only colours speech, so with notifications or speech off the
        # reminder has no audible effect: no context, no trace, no counter write.
        log = _redirect_trace(monkeypatch, tmp_path)
        config = _config(
            mode="auto", turns=DEFAULT_THRESHOLD - 1, notify=notify, speak=speak
        )
        assert NudgeHook(tmp_path).run(config) is None
        assert not log.exists()
        assert not (tmp_path / "vox.local.md").exists()

    def test_manual_mode_stays_silent(self, tmp_path: Path) -> None:
        assert NudgeHook(tmp_path).run(_config(mode="manual", turns=99)) is None

    def test_persist_failure_stays_silent(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = _config(mode="auto", turns=DEFAULT_THRESHOLD - 1)
        with (
            patch.object(ConfigStore, "write_fields", side_effect=OSError("read-only")),
            caplog.at_level(
                logging.WARNING, logger="punt_vox.plugins.claude_code.nudge_hook"
            ),
        ):
            assert NudgeHook(tmp_path).run(config) is None
        assert any("vibe-nudge" in r.getMessage() for r in caplog.records)

    def test_non_utf8_local_config_stays_silent_and_is_not_overwritten(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = tmp_path / "vox.local.md"
        original = b'---\nvibe_mode: "off"\n---\n\xff\n'
        path.write_bytes(original)

        # An unreadable file falls back to defaults, which are muted; unmute so the
        # nudge reaches the cadence write this test is about.
        config = replace(ConfigStore(tmp_path).read(), notify="y", speak="y")
        assert config.vibe_mode == "auto"
        assert NudgeHook(tmp_path).run(config) is None
        assert "vibe-nudge: cannot persist cadence" in caplog.text
        assert path.read_bytes() == original
