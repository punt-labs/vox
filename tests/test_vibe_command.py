"""Tests for the vibe->music orchestrator (src/punt_vox/mcp/vibe_command.py)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from _program_fakes import FakeProgramGateway

from punt_vox.core.client_errors import VoxdConnectionError
from punt_vox.core.config_writer import ConfigWriter
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.types.programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
)
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.core.vibe_trace import VibeTraceLog
from punt_vox.mcp.session_config import SessionConfig
from punt_vox.mcp.vibe_command import MusicPreference, VibeCommand


def _playing() -> ProgramStatus:
    return ProgramStatus.radio(None, NowPlaying(1, 1))


def _redirect_trace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``VibeTraceLog.default()`` at a temp ``logs`` dir and return its file.

    ``default()`` resolves ``log_dir() / "vibe-trace.log"``, and production
    ``log_dir()`` is ``<state>/logs`` -- so the redirect targets ``tmp/logs`` to
    mirror the real on-disk path a human greps, matching the autouse
    ``hermetic_vibe_trace`` fixture. ``record`` creates the ``logs`` dir itself,
    so this need not pre-make it. Patch before constructing the command whose
    ``__new__`` resolves the sink.
    """
    logs = tmp_path / "logs"
    monkeypatch.setattr("punt_vox.core.vibe_trace.log_dir", lambda: logs)
    return logs / "vibe-trace.log"


def _lines(log: Path) -> list[str]:
    """Return the recorded ``[vibe-trace]`` lines, or [] when nothing was written."""
    if not log.exists():
        return []
    return log.read_text(encoding="utf-8").splitlines()


class TestMusicPreference:
    """The style register the music tools keep current for the vibe hint."""

    def test_defaults_to_no_style(self) -> None:
        assert MusicPreference(VibeTraceLog.default()).style is None

    def test_selected_adopts_style(self) -> None:
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")
        pref.selected("techno")
        assert pref.style == "techno"

    def test_selected_without_style_clears(self) -> None:
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")
        pref.selected(None)
        assert pref.style is None

    def test_stopped_clears(self) -> None:
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")
        pref.stopped()
        assert pref.style is None

    def test_confirm_started_trace_names_the_created_style(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _redirect_trace(monkeypatch, tmp_path)
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")

        pref.confirm_started(CommandOutcome.ok(""), "techno", "wired")

        assert any("music on style=techno" in line for line in _lines(log))

    def test_a_refused_start_is_not_traced(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _redirect_trace(monkeypatch, tmp_path)
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")

        pref.confirm_started(CommandOutcome.rejected("no"), "techno", "wired")

        assert all("music on" not in line for line in _lines(log))

    def test_a_started_creation_keeps_the_playing_style(self) -> None:
        # ``music on`` plays nothing, so the genre that plays is unchanged.
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")
        pref.confirm_started(CommandOutcome.ok(""), "techno", "wired")
        assert pref.style == "flamenco"

    def test_a_started_creation_sets_no_style_when_nothing_plays(self) -> None:
        pref = MusicPreference(VibeTraceLog.default())
        pref.confirm_started(CommandOutcome.ok(""), "techno", "wired")
        assert pref.style is None

    def test_confirm_selected_lookup_failure_traces_an_unknown_style(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A failed lookup must not leave a proof line claiming a genre: the trace
        # says style=unknown, and the fault reaches the caller to report.
        log = _redirect_trace(monkeypatch, tmp_path)
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")

        def down() -> tuple[ProgramSummary, ...]:
            raise VoxdConnectionError("not running")

        with pytest.raises(VoxdConnectionError):
            pref.confirm_selected(
                CommandOutcome.ok(""), SelectionRequest(id="a3f1c9"), down
            )

        assert pref.style is None
        lines = _lines(log)
        assert any("music play style=unknown" in line for line in lines)
        assert all("music play style=flamenco" not in line for line in lines)


class TestVibeCommand:
    """apply() persists the vibe and hints at music only while a Program plays."""

    def test_hint_when_playing_names_style(self, tmp_path: Path) -> None:
        gateway = FakeProgramGateway(status=_playing())
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")

        command = VibeCommand(
            SessionConfig(), gateway, ConfigWriter(lambda: tmp_path), pref
        )
        result = json.loads(command.apply("relaxing", "[calm]", "manual"))

        assert result["music_hint"].startswith('Music is playing (style="flamenco")')
        assert result["music"] == {"playing": True, "style": "flamenco"}
        assert result["vibe"]["vibe"] == "relaxing"

    def test_no_hint_when_the_selection_emptied(self, tmp_path: Path) -> None:
        # The playing album's tracks are gone: status keeps the name and mode,
        # but nothing plays, so no hint may claim music is playing.
        fault = PlaybackFault.process_level(
            "no finished tracks are left to play", PlaybackFaultKind.NOTHING_TO_PLAY
        )
        stopped = ProgramStatus.radio(ProgramName("radio"), None, fault)
        gateway = FakeProgramGateway(status=stopped)

        command = VibeCommand(
            SessionConfig(),
            gateway,
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default(), "flamenco"),
        )
        result = json.loads(command.apply("relaxing", None, "manual"))

        assert "music_hint" not in result

    def test_no_hint_when_music_off(self, tmp_path: Path) -> None:
        gateway = FakeProgramGateway(status=ProgramStatus.idle())

        command = VibeCommand(
            SessionConfig(),
            gateway,
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default()),
        )
        result = json.loads(command.apply("relaxing", None, None))

        assert "music_hint" not in result
        assert "music" not in result

    def test_never_posts_a_switch_signal(self, tmp_path: Path) -> None:
        """Layering: the vibe path reads status only -- it never drives the Program."""
        gateway = FakeProgramGateway(status=_playing())

        pref = MusicPreference(VibeTraceLog.default(), "techno")
        VibeCommand(
            SessionConfig(), gateway, ConfigWriter(lambda: tmp_path), pref
        ).apply("wired", None, None)

        assert gateway.verbs() == ["status"]

    def test_emits_vibe_set_trace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _redirect_trace(monkeypatch, tmp_path)
        gateway = FakeProgramGateway(status=_playing())
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")

        VibeCommand(
            SessionConfig(), gateway, ConfigWriter(lambda: tmp_path), pref
        ).apply("relaxing", None, "manual")

        assert any(
            line.startswith("[vibe-trace] vibe set")
            and "music_playing=true" in line
            and "style=flamenco" in line
            and "hint_emitted=true" in line
            for line in _lines(log)
        )

    def test_trace_playing_unknown_style_is_playing_without_hint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Music audibly playing but style unknown: playing=true, hint_emitted=false.

        The trace reports the raw audible gate independent of the known style, so
        a re-pool that can't fire (no genre to name) never reads as not-playing.
        """
        log = _redirect_trace(monkeypatch, tmp_path)
        gateway = FakeProgramGateway(status=_playing())
        pref = MusicPreference(VibeTraceLog.default())  # no known style

        VibeCommand(
            SessionConfig(), gateway, ConfigWriter(lambda: tmp_path), pref
        ).apply("relaxing", None, "manual")

        assert any(
            "vibe set" in line
            and "music_playing=true" in line
            and "hint_emitted=false" in line
            for line in _lines(log)
        )

    def test_trace_not_playing_reports_music_playing_false(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Status available and idle: the trace reads the audible gate as false."""
        log = _redirect_trace(monkeypatch, tmp_path)
        gateway = FakeProgramGateway(status=ProgramStatus.idle())

        VibeCommand(
            SessionConfig(),
            gateway,
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default()),
        ).apply("relaxing", None, "manual")

        assert any(
            "vibe set" in line
            and "music_playing=false" in line
            and "hint_emitted=false" in line
            for line in _lines(log)
        )

    def test_trace_status_unavailable_reports_music_playing_unknown(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed status read is UNKNOWN, not off: the trace must not claim false.

        Reporting music_playing=false when the daemon is unreachable would mask an
        outage as "music is off" in the grep proof -- the true state is unknown.
        """
        log = _redirect_trace(monkeypatch, tmp_path)
        gateway = MagicMock()
        gateway.status.side_effect = VoxdConnectionError("not running")

        VibeCommand(
            SessionConfig(),
            gateway,
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default(), "flamenco"),
        ).apply("relaxing", None, "manual")

        assert any(
            "vibe set" in line
            and "music_playing=unknown" in line
            and "hint_emitted=false" in line
            for line in _lines(log)
        )

    def test_daemon_down_still_persists_no_hint(self, tmp_path: Path) -> None:
        """A status read that raises fails safe: mood persists, no hint, no crash."""
        gateway = MagicMock()
        gateway.status.side_effect = VoxdConnectionError("not running")
        pref = MusicPreference(VibeTraceLog.default(), "flamenco")

        result = json.loads(
            VibeCommand(
                SessionConfig(), gateway, ConfigWriter(lambda: tmp_path), pref
            ).apply("calm", None, "manual")
        )

        assert result["vibe"]["vibe"] == "calm"
        assert "music_hint" not in result

    def test_daemon_down_trace_carries_exception_detail(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The status-unavailable trace names the underlying failure.

        A bare "status unavailable" line masks a daemon connectivity/protocol
        fault; carrying the exception text keeps the failure diagnosable in the
        durable log a human greps.
        """
        log = _redirect_trace(monkeypatch, tmp_path)
        gateway = MagicMock()
        gateway.status.side_effect = VoxdConnectionError("connection refused")

        VibeCommand(
            SessionConfig(),
            gateway,
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default(), "flamenco"),
        ).apply("calm", None, "manual")

        assert any(
            "status unavailable" in line and "connection refused" in line
            for line in _lines(log)
        )

    def test_invalid_mode_reports_error(self, tmp_path: Path) -> None:
        command = VibeCommand(
            SessionConfig(),
            FakeProgramGateway(),
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default()),
        )
        assert "error" in json.loads(command.apply(None, None, "sideways"))

    def test_empty_change_reports_error(self, tmp_path: Path) -> None:
        command = VibeCommand(
            SessionConfig(),
            FakeProgramGateway(),
            ConfigWriter(lambda: tmp_path),
            MusicPreference(VibeTraceLog.default()),
        )
        assert "error" in json.loads(command.apply(None, None, None))


def test_a_notice_rides_the_reply_when_the_mood_is_rejected(tmp_path: Path) -> None:
    """A warning collected before the write was refused is not dropped."""

    def noticing() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        return tmp_path

    command = VibeCommand(
        SessionConfig(),
        FakeProgramGateway(),
        ConfigWriter(noticing),
        MusicPreference(VibeTraceLog.default()),
    )
    reply = json.loads(command.apply("two\nlines", None, None))

    assert set(reply) == {"error", "warning"}
    assert reply["warning"] == "vox.local.md left trackable: git said why"


def test_a_failed_write_leaves_the_session_as_it_was() -> None:
    """The session and the files never disagree after an error reply."""

    def held() -> Path:
        raise TimeoutError("another vox/punt process is writing .gitignore; retry")

    session = SessionConfig()
    session.refresh_from_config()  # what the command itself reads before it acts
    before = (session.vibe, session.vibe_tags, session.vibe_mode)
    command = VibeCommand(
        session,
        FakeProgramGateway(),
        ConfigWriter(held),
        MusicPreference(VibeTraceLog.default()),
    )

    reply = json.loads(command.apply("wired", "[fast]", "manual"))

    assert reply == {"error": "another vox/punt process is writing .gitignore; retry"}
    assert (session.vibe, session.vibe_tags, session.vibe_mode) == before


def test_a_write_that_lands_changes_the_session(tmp_path: Path) -> None:
    session = SessionConfig()
    command = VibeCommand(
        session,
        FakeProgramGateway(),
        ConfigWriter(lambda: tmp_path),
        MusicPreference(VibeTraceLog.default()),
    )

    reply = json.loads(command.apply("wired", "[fast]", "manual"))

    assert "error" not in reply
    assert (session.vibe, session.vibe_tags, session.vibe_mode) == (
        "wired",
        "[fast]",
        "manual",
    )


class _HeldTrace:
    """An in-memory vibe trace: the lines the command recorded, in order."""

    __slots__ = ("_lines",)
    _lines: list[str]

    def __new__(cls) -> _HeldTrace:
        self = super().__new__(cls)
        self._lines = []
        return self

    @property
    def lines(self) -> list[str]:
        """Return the recorded lines, oldest first."""
        return self._lines

    def record(self, event: str) -> None:
        self._lines.append(event)


def test_the_vibe_set_line_goes_to_the_injected_trace(tmp_path: Path) -> None:
    """The command opens no trace file: the one its preference holds gets the line."""
    trace = _HeldTrace()
    command = VibeCommand(
        SessionConfig(),
        FakeProgramGateway(),
        ConfigWriter(lambda: tmp_path),
        MusicPreference(trace, "flamenco"),
    )
    reply = json.loads(command.apply("calm", None, None))
    assert reply["vibe"]["vibe"] == "calm"
    assert len(trace.lines) == 1
    assert trace.lines[0].startswith("vibe set mood=calm ")
    assert trace.lines[0].endswith(" style=flamenco")
