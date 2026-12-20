"""Tests for punt_vox.mcp.modes -- the ``mic:notify`` and ``mic:speak`` tools."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from punt_vox.core.config import ConfigStore
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.mcp.modes import ModeTools
from punt_vox.mcp.session_config import SessionConfig


def _tools(session: SessionConfig, directory: Path) -> ModeTools:
    return ModeTools(lambda: session, lambda: directory)


def test_notify_persists_the_mode(tmp_path: Path) -> None:
    session = SessionConfig()
    reply = json.loads(_tools(session, tmp_path).notify("c"))
    assert reply["notify"]["notify"] == "c"
    assert session.notify == "c"
    assert ConfigStore(tmp_path).read_field("notify") == "c"


def test_speak_persists_the_mode(tmp_path: Path) -> None:
    session = SessionConfig()
    assert json.loads(_tools(session, tmp_path).speak("y")) == {"speak": "y"}
    assert session.speak == "y"
    assert ConfigStore(tmp_path).read_field("speak") == "y"


def test_speak_rejects_an_unknown_mode_without_writing(tmp_path: Path) -> None:
    reply = json.loads(_tools(SessionConfig(), tmp_path).speak("loud"))
    assert reply == {"error": "Invalid mode 'loud'. Use y/n."}
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_fault_resolving_the_directory_is_an_error_envelope(tool: str) -> None:
    def held() -> Path:
        raise TimeoutError("another vox/punt process is writing .gitignore; retry")

    tools = ModeTools(SessionConfig, held)
    reply = json.loads(tools.notify("y") if tool == "notify" else tools.speak("y"))
    assert reply == {"error": "another vox/punt process is writing .gitignore; retry"}


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_notice_raised_by_the_write_rides_the_reply(
    tmp_path: Path, tool: str
) -> None:
    def noticing() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        return tmp_path

    tools = ModeTools(SessionConfig, noticing)
    reply = json.loads(tools.notify("y") if tool == "notify" else tools.speak("y"))
    assert reply["warning"] == "vox.local.md left trackable: git said why"
    assert "error" not in reply


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_failed_write_leaves_the_session_as_it_was(tool: str) -> None:
    """The session and the files never disagree after an error reply."""

    def held() -> Path:
        raise TimeoutError("another vox/punt process is writing .gitignore; retry")

    session = SessionConfig()
    session.refresh_from_config()  # what the tool itself reads before it acts
    before = (session.notify, session.speak, session.speak_explicit)
    tools = ModeTools(lambda: session, held)

    reply = json.loads(tools.notify("c") if tool == "notify" else tools.speak("y"))

    assert "error" in reply
    assert (session.notify, session.speak, session.speak_explicit) == before


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_notice_rides_the_error_reply_too(tool: str) -> None:
    def noticing_then_failing() -> Path:
        SeedNotices.report("vox.local.md left trackable: git said why")
        raise PermissionError(13, "Permission denied", "/repo/.punt-labs/vox")

    tools = ModeTools(SessionConfig, noticing_then_failing)
    reply = json.loads(tools.notify("y") if tool == "notify" else tools.speak("y"))

    assert set(reply) == {"error", "warning"}
    assert reply["warning"] == "vox.local.md left trackable: git said why"


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_a_fault_refreshing_the_session_is_an_error_envelope(
    tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading the config can fail too; the reply is the same clean error."""

    def malformed(_session: SessionConfig, *, strict: bool = False) -> None:
        raise ValueError("vox.md frontmatter is malformed")

    monkeypatch.setattr(SessionConfig, "refresh_from_config", malformed)
    tools = _tools(SessionConfig(), tmp_path)

    reply = json.loads(tools.notify("c") if tool == "notify" else tools.speak("y"))

    assert reply == {"error": "vox.md frontmatter is malformed"}
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("tool", ["notify", "speak"])
def test_an_undecodable_vox_md_is_an_error_naming_the_file(
    tool: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A vox.md that is not UTF-8 is refused, never read as the defaults."""
    monkeypatch.setattr("punt_vox.mcp.config_dir.ConfigDir.resolve", lambda: tmp_path)
    (tmp_path / "vox.md").write_bytes(b"---\nvoice: caf\xe9\n---\n")
    session = SessionConfig()
    tools = _tools(session, tmp_path)

    reply = json.loads(tools.notify("c") if tool == "notify" else tools.speak("y"))

    assert reply["error"].startswith(f"{tmp_path / 'vox.md'} is not valid UTF-8")
    assert not (tmp_path / "vox.local.md").exists()


@pytest.mark.parametrize("tool", ["notify", "speak"])
@pytest.mark.parametrize("shape", ["unclosed fence", "directory"])
def test_an_unreadable_vox_md_is_an_error_naming_the_file(
    tool: str, shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("punt_vox.mcp.config_dir.ConfigDir.resolve", lambda: tmp_path)
    tracked = tmp_path / "vox.md"
    if shape == "directory":
        tracked.mkdir()
    else:
        tracked.write_text("---\nvoice: matilda\n", encoding="utf-8")
    tools = _tools(SessionConfig(), tmp_path)

    reply = json.loads(tools.notify("c") if tool == "notify" else tools.speak("y"))

    assert str(tracked) in reply["error"]
    assert not (tmp_path / "vox.local.md").exists()


def test_a_refusal_is_a_clean_file_and_cause_without_errno_noise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("punt_vox.mcp.config_dir.ConfigDir.resolve", lambda: tmp_path)
    tracked = tmp_path / "vox.md"
    tracked.write_text("---\nvoice: matilda\n", encoding="utf-8")

    reply = json.loads(_tools(SessionConfig(), tmp_path).notify("c"))

    assert reply == {"error": f"{tracked}: no closing ---"}


def test_a_refusal_logs_a_warning_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("punt_vox.mcp.config_dir.ConfigDir.resolve", lambda: tmp_path)
    (tmp_path / "vox.md").write_bytes(b"---\nvoice: caf\xe9\n---\n")

    _tools(SessionConfig(), tmp_path).speak("y")

    records = [r for r in caplog.records if r.name == "punt_vox.core.config_writer"]
    assert [r.levelname for r in records] == ["WARNING"]
    assert records[0].exc_info is None
