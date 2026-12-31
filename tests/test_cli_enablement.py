"""Tests for the ``vox enable`` / ``vox disable`` CLI verbs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import typer
from _git_sandbox import git, init_repo
from _installers import INSTALLERS
from _settings_daemon import InProcessSettingsDaemon
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.cli.enablement import EnablementCli, build_enablement_commands
from punt_vox.cli.io import OutputFlags
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.core.dirs import find_config_dir, writable_config_dir
from punt_vox.core.types.session_settings import SettingsReply
from punt_vox.setup.installer_registry import InstallerRegistry

if TYPE_CHECKING:
    from punt_vox.core.enablement_status import EffectiveEnablement
    from punt_vox.setup.enablement import RepoEnablement

_IMPORT = "@.punt-labs/vox/CLAUDE.md"


def _point_repo_at(monkeypatch: pytest.MonkeyPatch, root: Path | None) -> None:
    def fake_root(start: Path | None = None) -> Path | None:
        return root

    monkeypatch.setattr("punt_vox.setup.enablement_wiring.find_repo_root", fake_root)


def test_enable_writes_marker_and_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    result = CliRunner().invoke(app, ["enable", "--scope", "project"])
    assert result.exit_code == 0
    assert (tmp_path / ".punt-labs" / "vox" / "enabled").is_file()
    assert _IMPORT in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")


def test_enable_reports_ask_rules_apart_from_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    result = CliRunner().invoke(app, ["enable", "--scope", "project"])
    assert result.exit_code == 0
    lines = result.output.splitlines()
    allowed = next(line for line in lines if line.startswith("allowed in"))
    prompts = next(line for line in lines if line.startswith("still prompts:"))
    assert "Bash(vox:*)" in allowed
    assert "Bash(vox enable:*)" not in allowed
    assert "Bash(vox enable:*)" not in prompts
    assert "mcp__plugin_vox_mic__enablement" not in prompts
    assert "Bash(vox disable *--purge*)" in prompts
    assert "Bash(vox daemon:*)" not in prompts


def test_enable_shows_the_bootstrap_warning_for_a_differing_guide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    runner = CliRunner()
    runner.invoke(app, ["enable", "--scope", "project"])
    subtree = tmp_path / ".punt-labs" / "vox"
    (subtree / ".vendored-manifest").unlink()
    (subtree / "CLAUDE.md").write_text("# an older guide\n", encoding="utf-8")

    result = runner.invoke(app, ["enable", "--scope", "project", "--refresh"])

    # The CLI's log handler writes the warning to stderr, home shortened to ~.
    assert result.exit_code == 0
    assert "[WARNING]" in result.output
    assert (
        ".punt-labs/vox/CLAUDE.md, which differs from the shipped copy" in result.output
    )


def test_plain_enable_warns_before_a_later_refresh_replaces_a_hand_written_guide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first inventory-aware write names the differing guide (PLD-9)."""
    _point_repo_at(monkeypatch, tmp_path)
    runner = CliRunner()
    guide = tmp_path / ".punt-labs" / "vox" / "CLAUDE.md"
    guide.parent.mkdir(parents=True)
    guide.write_text("# written by hand\n", encoding="utf-8")

    plain = runner.invoke(app, ["enable", "--scope", "project"])

    assert plain.exit_code == 0
    assert "[WARNING]" in plain.output
    assert (
        ".punt-labs/vox/CLAUDE.md differs from the shipped copy; "
        "`vox enable --refresh` will replace it"
    ) in plain.output
    assert guide.read_text(encoding="utf-8") == "# written by hand\n"

    refresh = runner.invoke(app, ["enable", "--scope", "project", "--refresh"])

    assert refresh.exit_code == 0
    assert guide.read_text(encoding="utf-8") != "# written by hand\n"


def test_refresh_reports_a_removed_file_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    runner = CliRunner()
    runner.invoke(app, ["enable", "--scope", "project"])
    subtree = tmp_path / ".punt-labs" / "vox"
    (subtree / "old.md").write_text("retired\n", encoding="utf-8")
    (subtree / ".vendored-manifest").write_text(
        ".vendored-manifest\nCLAUDE.md\nold.md\n", encoding="utf-8"
    )

    result = runner.invoke(app, ["enable", "--scope", "project", "--refresh"])

    assert result.exit_code == 0
    assert ".punt-labs/vox/old.md, no longer shipped" in result.output


def test_enable_json_carries_the_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    runner = CliRunner()
    runner.invoke(app, ["enable", "--scope", "project"])
    subtree = tmp_path / ".punt-labs" / "vox"
    (subtree / "old.md").write_text("retired\n", encoding="utf-8")
    (subtree / ".vendored-manifest").write_text(
        ".vendored-manifest\nCLAUDE.md\nold.md\n", encoding="utf-8"
    )

    result = runner.invoke(app, ["enable", "--scope", "project", "--refresh", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["warning"] == f"removed {subtree / 'old.md'}, no longer shipped"


def test_a_clean_enable_json_has_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)

    result = CliRunner().invoke(app, ["enable", "--scope", "project", "--json"])

    assert result.exit_code == 0
    assert "warning" not in json.loads(result.stdout)


def test_disable_removes_marker_leaves_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    runner = CliRunner()
    runner.invoke(app, ["enable", "--scope", "project"])
    result = runner.invoke(app, ["disable", "--scope", "project"])
    assert result.exit_code == 0
    assert not (tmp_path / ".punt-labs" / "vox" / "enabled").is_file()
    assert _IMPORT not in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    # Non-destructive: the dormant subtree survives.
    assert (tmp_path / ".punt-labs" / "vox").is_dir()


def test_disable_purge_removes_subtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_repo_at(monkeypatch, tmp_path)
    runner = CliRunner()
    runner.invoke(app, ["enable", "--scope", "project"])
    result = runner.invoke(app, ["disable", "--scope", "project", "--purge"])
    assert result.exit_code == 0
    assert not (tmp_path / ".punt-labs" / "vox").is_dir()
    assert _IMPORT not in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")


def test_enable_outside_a_repo_fails_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _point_repo_at(monkeypatch, None)
    result = CliRunner().invoke(app, ["enable"])
    assert result.exit_code == 1
    assert "git repository" in result.output.lower()


@pytest.mark.parametrize("verb", ["enable", "disable"])
def test_a_missing_installer_exits_1_with_one_line_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    """An empty registry is a boundary fault: one ``vox:`` line, exit 1."""
    _point_repo_at(monkeypatch, tmp_path)
    bare = typer.Typer()
    formatter = OutputFormatter()
    build_enablement_commands(
        bare, formatter, OutputFlags(formatter), InstallerRegistry()
    )
    result = CliRunner().invoke(bare, [verb, "--scope", "project"])

    assert result.exit_code == 1
    assert result.stderr.startswith("vox: no installer registered for 'claude-code'")
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert list(tmp_path.iterdir()) == []


def test_a_key_error_inside_the_transition_is_a_traceback_not_a_one_liner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a missing installer is a reported fault; a bug in a step propagates."""
    _point_repo_at(monkeypatch, tmp_path)

    def broken(enablement: RepoEnablement) -> EffectiveEnablement:
        raise KeyError(enablement.root)

    with pytest.raises(KeyError):
        EnablementCli._transition(INSTALLERS, "project", broken)


def test_enable_with_symlinked_marker_exits_cleanly_target_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An untrusted repo plants .punt-labs/vox/enabled as a symlink to a secret.
    # `vox enable` must refuse (exit 1, clean stderr) and never overwrite the
    # target -- the O_NOFOLLOW guard mapped to a ValueError the CLI catches.
    _point_repo_at(monkeypatch, tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("PRIVATE KEY\n", encoding="utf-8")
    vox = tmp_path / ".punt-labs" / "vox"
    vox.mkdir(parents=True)
    (vox / "enabled").symlink_to(secret)

    result = CliRunner().invoke(app, ["enable", "--scope", "project"])
    assert result.exit_code == 1
    assert "symlink at a tool-owned path" in result.output
    assert "Traceback" not in result.output
    assert secret.read_text(encoding="utf-8") == "PRIVATE KEY\n"


def _write_malformed_settings(repo: Path) -> None:
    settings = repo / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"permissions": {"allow": "not-a-list"}}', encoding="utf-8")


def test_enable_with_malformed_settings_exits_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A malformed .claude/settings.json makes the SettingsRegistration guard raise
    # ValueError from inside enable() -- not the not-a-repo case. The CLI must map
    # it to a clean stderr message and exit 1, never dump a traceback.
    _point_repo_at(monkeypatch, tmp_path)
    _write_malformed_settings(tmp_path)
    result = CliRunner().invoke(app, ["enable", "--scope", "project"])
    assert result.exit_code == 1
    assert "permissions.allow must be a JSON array" in result.output
    assert "Traceback" not in result.output


def test_disable_with_malformed_settings_exits_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same guard fires on the disable path (deregister reads settings.json);
    # the CLI maps the ValueError to a clean exit 1, never a traceback.
    _point_repo_at(monkeypatch, tmp_path)
    _write_malformed_settings(tmp_path)
    result = CliRunner().invoke(app, ["disable", "--scope", "project"])
    assert result.exit_code == 1
    assert "permissions.allow must be a JSON array" in result.output
    assert "Traceback" not in result.output


def test_enable_with_write_failure_exits_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A write that fails with OSError (permission denied, ENOSPC) during enable()
    # must map to the same clean exit 1 + stderr the ValueError paths give -- the
    # CLI catch is symmetric with the MCP surface, never a raw traceback.
    _point_repo_at(monkeypatch, tmp_path)

    def deny_write(_self: object, _text: str) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(
        "punt_vox.setup.tool_owned_file.ToolOwnedFile.write", deny_write
    )
    result = CliRunner().invoke(app, ["enable", "--scope", "project"])
    assert result.exit_code == 1
    assert "vox: " in result.output
    assert "Permission denied" in result.output
    assert "Traceback" not in result.output
    # The typer.Exit is what surfaced, not the raw OSError.
    assert not isinstance(result.exception, PermissionError)


@pytest.fixture
def repo_tracking_a_state_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A checkout whose index holds ``VOX.local.md`` and not ``vox.local.md``."""
    repo = init_repo(tmp_path / "repo")
    own = repo / ".punt-labs" / "vox"
    own.mkdir(parents=True)
    (own / "vox.md").write_text('---\nvoice: "x"\n---\n', encoding="utf-8")
    blob = git(repo, "hash-object", "-w", "--stdin").strip()
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{_VARIANT}")
    monkeypatch.chdir(repo)
    monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", writable_config_dir)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", find_config_dir)
    return own


_VARIANT = ".punt-labs/vox/VOX.local.md"


def test_notify_refuses_a_state_file_tracked_under_another_spelling(
    repo_tracking_a_state_variant: Path,
) -> None:
    """The write stops, names what git tracks, and leaves no vox.local.md."""
    own = repo_tracking_a_state_variant
    result = CliRunner().invoke(app, ["notify", "continuous"])

    assert result.exit_code == 1, result.output
    refusal = f"{own / 'vox.local.md'} is tracked in git as '{_VARIANT}'"
    assert f"Error: {refusal}" in result.output
    assert "Traceback" not in result.output
    assert not (own / "vox.local.md").exists()


def test_notify_json_reports_the_refusal_as_an_error_object(
    repo_tracking_a_state_variant: Path,
) -> None:
    own = repo_tracking_a_state_variant
    result = CliRunner().invoke(app, ["notify", "continuous", "--json"])

    assert result.exit_code == 1
    refusal = f"{own / 'vox.local.md'} is tracked in git as '{_VARIANT}'"
    assert json.loads(result.stdout) == {"error": refusal}
    assert not (own / "vox.local.md").exists()


_REFUSED = SettingsReply(error="vox.md: no closing ---", warning="left trackable")


@pytest.mark.parametrize(
    "command", [["notify", "off"], ["speak", "off"], ["vibe", "calm"]]
)
def test_a_refusal_shows_its_warning_with_the_error(
    command: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> SettingsReply:
        return _REFUSED

    monkeypatch.setattr(InProcessSettingsDaemon, "session_settings", refuse)

    text = CliRunner().invoke(app, command)
    as_json = CliRunner().invoke(app, ["--json", *command])

    assert (text.exit_code, as_json.exit_code) == (1, 1)
    assert text.stderr.splitlines() == [
        "Error: vox.md: no closing ---",
        "Warning: left trackable",
    ]
    assert json.loads(as_json.stdout) == {
        "error": "vox.md: no closing ---",
        "warning": "left trackable",
    }
