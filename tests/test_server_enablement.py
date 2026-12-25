"""Tests for the ``mic`` enablement tool and CLI/MCP marker parity."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from _git_sandbox import init_repo
from _installers import INSTALLERS
from fastmcp import Client
from typer.testing import CliRunner

import punt_vox.mcp.server as srv
from punt_vox.__main__ import app
from punt_vox.core.enablement_status import EffectiveEnablement, EnablementScope
from punt_vox.mcp.enablement import EnablementTool
from punt_vox.plugins.claude_code.settings_registration import SettingsRegistration
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.installer_registry import InstallerRegistry

_IMPORT = "@.punt-labs/vox/CLAUDE.md"


def _tool(repo: Path) -> EnablementTool:
    def _factory(scope: EnablementScope = "local") -> RepoEnablement:
        return RepoEnablements(repo, INSTALLERS).scoped(scope)

    return EnablementTool(_factory)


def _marker(repo: Path) -> Path:
    return repo / ".punt-labs" / "vox" / "enabled"


def test_enable_action_writes_marker_and_import(tmp_path: Path) -> None:
    reply = json.loads(_tool(tmp_path).dispatch("enable", scope="project"))
    assert reply["action"] == "enable"
    assert reply["enabled"] is True
    assert reply["repo"] == str(tmp_path)
    assert _marker(tmp_path).is_file()
    assert _IMPORT in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")


@pytest.mark.subprocess
def test_an_uncovered_lock_reaches_the_reply(tmp_path: Path) -> None:
    """The warning a log line alone would carry is in the tool's answer."""
    repo = init_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text("!.*.punt-import.lock\n", encoding="utf-8")

    reply = json.loads(_tool(repo).dispatch("enable"))

    assert reply["enabled"] is True
    # One string, as the settings tools carry it, for the panel's warning line.
    reason = "is not gitignored and cannot be: .gitignore:1:!.*.punt-import.lock"
    assert reply["warning"].split("; ") == [
        f".CLAUDE.local.md.punt-import.lock {reason} re-includes it",
        f".claude/.settings.local.json.punt-import.lock {reason} re-includes it",
    ]


@pytest.mark.subprocess
def test_no_warning_for_a_file_whose_writer_takes_no_lock(tmp_path: Path) -> None:
    """The marker, guide and disabled files are written without a sibling lock."""
    repo = init_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(
        ".punt-labs/local/vox/*\n"
        "CLAUDE.local.md\n"
        ".claude/settings.local.json\n"
        "!.*.punt-import.lock\n",
        encoding="utf-8",
    )

    reply = json.loads(_tool(repo).dispatch("enable"))

    assert reply["enabled"] is True
    assert ".punt-labs/local/vox/" not in reply["warning"]
    assert ".CLAUDE.local.md.punt-import.lock" in reply["warning"]


def test_a_clean_enable_carries_no_warning(tmp_path: Path) -> None:
    reply = json.loads(_tool(tmp_path).dispatch("enable", scope="project"))
    assert "warning" not in reply


def test_a_bootstrap_replacement_reaches_the_reply(tmp_path: Path) -> None:
    tool = _tool(tmp_path)
    tool.dispatch("enable", scope="project")
    subtree = tmp_path / ".punt-labs" / "vox"
    (subtree / ".vendored-manifest").unlink()
    (subtree / "CLAUDE.md").write_text("# an older guide\n", encoding="utf-8")

    reply = json.loads(tool.dispatch("enable", scope="project", refresh=True))

    assert reply["warning"] == (
        f"replacing {subtree / 'CLAUDE.md'}, which differs from the shipped copy"
    )


def test_a_refresh_removal_reaches_the_reply(tmp_path: Path) -> None:
    tool = _tool(tmp_path)
    tool.dispatch("enable", scope="project")
    subtree = tmp_path / ".punt-labs" / "vox"
    (subtree / "old.md").write_text("retired\n", encoding="utf-8")
    (subtree / ".vendored-manifest").write_text(
        ".vendored-manifest\nCLAUDE.md\nold.md\n", encoding="utf-8"
    )

    reply = json.loads(tool.dispatch("enable", scope="project", refresh=True))

    assert reply["warning"] == f"removed {subtree / 'old.md'}, no longer shipped"


def test_a_later_failure_keeps_the_collected_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _tool(tmp_path)
    tool.dispatch("enable", scope="project")
    subtree = tmp_path / ".punt-labs" / "vox"
    (subtree / "old.md").write_text("retired\n", encoding="utf-8")
    (subtree / ".vendored-manifest").write_text(
        ".vendored-manifest\nCLAUDE.md\nold.md\n", encoding="utf-8"
    )

    def refuse(_self: SettingsRegistration) -> bool:
        raise OSError(30, "Read-only file system", "settings.json")

    monkeypatch.setattr(SettingsRegistration, "register", refuse)
    reply = json.loads(tool.dispatch("enable", scope="project", refresh=True))

    assert "Read-only file system" in reply["error"]
    assert reply["warning"] == f"removed {subtree / 'old.md'}, no longer shipped"


def test_a_collision_is_the_replys_error(tmp_path: Path) -> None:
    subtree = tmp_path / ".punt-labs" / "vox"
    subtree.mkdir(parents=True)
    (subtree / ".vendored-manifest").write_text(".vendored-manifest\n", "utf-8")
    (subtree / "CLAUDE.md").write_text("# someone else's\n", encoding="utf-8")

    reply = json.loads(_tool(tmp_path).dispatch("enable", scope="project"))

    assert reply["error"].startswith(f"collision: {subtree / 'CLAUDE.md'} exists")
    assert not _marker(tmp_path).exists()


def test_disable_action_removes_marker_and_import(tmp_path: Path) -> None:
    tool = _tool(tmp_path)
    tool.dispatch("enable", scope="project")
    reply = json.loads(tool.dispatch("disable", scope="project"))
    assert reply["action"] == "disable"
    assert reply["enabled"] is False
    assert not _marker(tmp_path).is_file()
    assert _IMPORT not in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("arguments", "accepted"),
    [
        ({"action": "true"}, "'enable' or 'disable'"),
        ({"action": "enable", "scope": "global"}, "'project' or 'local'"),
    ],
)
@pytest.mark.asyncio
async def test_a_value_outside_the_schema_is_refused_before_any_change(
    arguments: dict[str, object], accepted: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Any action but "enable" runs disable, so the schema must refuse a bad one
    # before the tool opens a repository.
    opened: list[EnablementScope] = []

    def record(
        _directory: Path, _installers: InstallerRegistry, scope: EnablementScope
    ) -> RepoEnablement:
        opened.append(scope)
        raise ValueError("the tool must not open a repository")

    monkeypatch.setattr(RepoEnablements, "enclosing", record)
    async with Client(srv.mcp) as client:
        reply = await client.call_tool("enablement", arguments, raise_on_error=False)

    text = " | ".join(getattr(part, "text", "") for part in reply.content)
    assert reply.is_error
    assert accepted in text
    assert opened == []


def test_outside_a_repo_is_a_clean_error_object() -> None:
    def raiser(_scope: EnablementScope = "local") -> RepoEnablement:
        raise ValueError("not inside a git repository")

    reply = json.loads(EnablementTool(raiser).dispatch("enable"))
    assert "error" in reply
    assert "git repository" in reply["error"]


def test_enable_oserror_is_a_clean_error_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A filesystem failure inside enable() (permission-denied, ENOSPC, a racing
    # removal) must be reported as an error object, never raised across the tool
    # boundary.
    def boom(
        _self: RepoEnablement,
        *,
        refresh: bool = False,
        clear_opt_out: bool = False,
    ) -> EffectiveEnablement:
        raise OSError("permission denied")

    monkeypatch.setattr(RepoEnablement, "enable", boom)
    reply = json.loads(_tool(tmp_path).dispatch("enable", scope="project"))
    assert "error" in reply
    assert "permission denied" in reply["error"]
    assert not _marker(tmp_path).is_file()


def test_malformed_settings_json_is_a_clean_error_object(tmp_path: Path) -> None:
    # A malformed .claude/settings.json makes SettingsRegistration raise ValueError
    # from inside enable() -- not an OSError. The tool must still return a clean
    # error object, never let the ValueError cross the MCP boundary (never-raise).
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"permissions": "not-an-object"}', encoding="utf-8")

    reply = json.loads(_tool(tmp_path).dispatch("enable", scope="project"))
    assert "error" in reply
    assert "permissions must be a JSON object" in reply["error"]
    # enable() writes the marker last, so an abort on the settings step leaves the
    # repo observably OFF -- no marker.
    assert not _marker(tmp_path).is_file()


def test_enable_symlinked_marker_is_a_clean_error_object(tmp_path: Path) -> None:
    # An untrusted repo plants .punt-labs/vox/enabled as a symlink to a secret.
    # The MCP tool must refuse (clean error object, never raise across the
    # boundary) and never overwrite the link target -- the ValueError from the
    # O_NOFOLLOW guard is caught by dispatch's (OSError, ValueError) handler.
    secret = tmp_path / "secret.txt"
    secret.write_text("PRIVATE KEY\n", encoding="utf-8")
    vox = tmp_path / ".punt-labs" / "vox"
    vox.mkdir(parents=True)
    (vox / "enabled").symlink_to(secret)

    reply = json.loads(_tool(tmp_path).dispatch("enable", scope="project"))
    assert "error" in reply
    assert "symlink at a tool-owned path" in reply["error"]
    assert (vox / "enabled").is_symlink()
    assert secret.read_text(encoding="utf-8") == "PRIVATE KEY\n"


def test_disable_reports_observed_state_not_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # "enabled" reports the observed marker state, not the action's intent: a
    # disable that could not remove the marker must not claim the repo is off.
    tool = _tool(tmp_path)
    tool.dispatch("enable", scope="project")

    def noop(_self: RepoEnablement, *, opt_out: bool = False) -> EffectiveEnablement:
        return _self.effective_state

    monkeypatch.setattr(RepoEnablement, "disable", noop)
    reply = json.loads(tool.dispatch("disable", scope="project"))
    assert reply["action"] == "disable"
    # The marker still exists (disable was a no-op), so the observed state is on.
    assert reply["enabled"] is True
    assert _marker(tmp_path).is_file()


def test_cli_and_mcp_write_byte_identical_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One marker, two doors (§2.14): the CLI `vox enable` and the MCP enablement
    # action must produce byte-identical marker files.
    cli_repo = tmp_path / "cli"
    mcp_repo = tmp_path / "mcp"
    cli_repo.mkdir()
    mcp_repo.mkdir()

    def fake_root(start: Path | None = None) -> Path | None:
        return cli_repo

    monkeypatch.setattr("punt_vox.setup.enablement_wiring.find_repo_root", fake_root)
    CliRunner().invoke(app, ["enable", "--scope", "project"])
    _tool(mcp_repo).dispatch("enable", scope="project")

    assert _marker(cli_repo).read_bytes() == _marker(mcp_repo).read_bytes()
