"""Acceptance tests for the amended Punt Labs tool-enable-disable standard.

Covers:
- Default local scope vs explicit ``--scope project`` (CLI & MCP)
- Local purge refusing tracked files, nested repositories and unreadable
  directories (the guard itself is tested in ``test_personal_target_guard.py``)
- Effective state precedence and deciding-file reporting (status & doctor)
- Committed opt-out (``--opt-out``, refusal in both scopes, ``--clear-opt-out``)
- Local disable overriding project enablement (``disabled`` marker + shared guide note)
- Refresh-only guide deposit (ordinary enable preserves guide; ``--refresh`` updates)
- Byte-preserving no-op writes and sorted insertion (reversed enable order parity)
- Shell hook effective-state gate (``vox_hook_is_enabled``)
- Dormant MCP tools when repo is off (while ``enablement`` and ``status`` stay live)
- Personal preference isolation (``git status --porcelain`` stays empty after toggles)
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from _git_sandbox import (
    break_head,
    commit_all,
    corrupt_index,
    git,
    git_failure,
    init_repo,
)
from _host_tools import BASH
from _installers import INSTALLERS
from _vox_repos import (
    init_repo_with_baseline,
    parent_with_submodule_at,
    repo_with_tracked_local_state,
)
from fastmcp import Client
from mcp_types import TextContent
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.core.config import ConfigStore
from punt_vox.core.enablement_state import EnablementState
from punt_vox.core.enablement_status import EnablementScope
from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.personal_target_guard import PersonalTargetGuard
from punt_vox.core.rooted_git import GitError
from punt_vox.mcp.enablement import EnablementTool
from punt_vox.mcp.server import mcp
from punt_vox.plugins.claude_code.claude_md import ClaudeMdImport
from punt_vox.plugins.claude_code.settings_registration import SettingsRegistration
from punt_vox.setup.deposited_files import DepositedGuide
from punt_vox.setup.doctor_guide_files import GuideFiles
from punt_vox.setup.enablement import RepoEnablement
from punt_vox.setup.enablement_wiring import RepoEnablements
from punt_vox.setup.guide_stamp import GuideStamp

_HOOKS_DIR = Path(__file__).resolve().parent.parent / "plugin" / "hooks"


_git = git
_init_repo_with_baseline = init_repo_with_baseline
_repo_with_tracked_local_state = repo_with_tracked_local_state


def _porcelain(repo: Path) -> str:
    return _git(
        repo,
        "-c",
        "core.excludesFile=/dev/null",
        "status",
        "--porcelain=v1",
        "-uall",
    ).strip()


def _point_repo(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    def _fake_root(_start: Path | None = None) -> Path:
        return repo

    monkeypatch.setattr("punt_vox.setup.enablement_wiring.find_repo_root", _fake_root)
    monkeypatch.setattr("punt_vox.core.enablement_state.find_repo_root", _fake_root)
    monkeypatch.setattr("punt_vox.setup.doctor_guide_files.find_repo_root", _fake_root)


# ---------------------------------------------------------------------------
# Default local scope & zero tracked churn
# ---------------------------------------------------------------------------


@pytest.mark.subprocess
def test_local_enable_and_toggles_leave_git_status_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    _point_repo(monkeypatch, repo)

    runner = CliRunner()
    res = runner.invoke(app, ["enable"])
    assert res.exit_code == 0, res.output
    assert (repo / ".punt-labs" / "local" / "vox" / "enabled").is_file()
    assert (repo / ".punt-labs" / "local" / "vox" / "CLAUDE.md").is_file()
    assert "@.punt-labs/local/vox/CLAUDE.md" in (repo / "CLAUDE.local.md").read_text()
    assert (repo / ".claude" / "settings.local.json").is_file()
    assert not (repo / ".punt-labs" / "vox" / "enabled").exists()
    assert not (repo / "CLAUDE.md").exists()
    assert not (repo / ".claude" / "settings.json").exists()
    assert _porcelain(repo) == ""

    # Personal preference writes land in gitignored vox.local.md; git stays clean.
    store = ConfigStore(repo / ".punt-labs" / "vox")
    store.write_fields(
        {"notify": "c", "speak": "y", "voice": "matilda", "provider": "elevenlabs"}
    )
    assert not (repo / ".punt-labs" / "vox" / "vox.md").exists()
    assert (repo / ".punt-labs" / "vox" / "vox.local.md").is_file()
    assert _porcelain(repo) == ""

    # Disable local scope; git stays clean.
    res_off = runner.invoke(app, ["disable"])
    assert res_off.exit_code == 0, res_off.output
    assert not (repo / ".punt-labs" / "local" / "vox" / "enabled").exists()
    assert _porcelain(repo) == ""


@pytest.mark.subprocess
@pytest.mark.parametrize("local_on", [False, True], ids=["off", "on"])
def test_personal_choice_survives_a_project_default_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, local_on: bool
) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    _point_repo(monkeypatch, repo)
    project = RepoEnablements(repo, INSTALLERS).scoped("project")
    if local_on:
        project.enable()
    before = _porcelain(repo)
    action = "enable" if local_on else "disable"
    reply = CliRunner().invoke(app, [action])
    assert reply.exit_code == 0, reply.output
    assert _porcelain(repo) == before
    if local_on:
        project.disable()
    else:
        project.enable()
    assert EnablementState.resolve(repo).on is local_on
    assert (_run_hook_gate(repo) == 0) is local_on
    if local_on:
        assert (repo / ".punt-labs/local/vox/CLAUDE.md").is_file()
        host = (repo / "CLAUDE.local.md").read_text()
        assert "@.punt-labs/local/vox/CLAUDE.md" in host
        assert "Bash(vox:*)" in (repo / ".claude/settings.local.json").read_text()
    project.disable(opt_out=True)
    assert not EnablementState.resolve(repo).on
    assert _run_hook_gate(repo) != 0


@pytest.mark.subprocess
def test_local_enable_auto_excludes_when_gitignore_baseline_missing(
    tmp_path: Path,
) -> None:
    """Bare local enable works in any git repo via .git/info/exclude with clean git."""
    _git(tmp_path, "init", "--quiet", "--template=")
    state = RepoEnablements(tmp_path, INSTALLERS).scoped("local").enable()
    assert state.on is True
    assert state.status == "enabled_local"
    assert (tmp_path / ".punt-labs" / "local" / "vox" / "enabled").exists()
    assert not (tmp_path / ".gitignore").exists()
    assert _porcelain(tmp_path) == ""
    exclude = (tmp_path / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert ".punt-labs/local/" in exclude
    assert "CLAUDE.local.md" in exclude


@pytest.mark.subprocess
class TestGitCannotAnswer:
    """A git failure is never read as "untracked" or "not ignored"."""

    @pytest.fixture
    def parent_with_submodule(self, tmp_path: Path) -> Path:
        return parent_with_submodule_at(tmp_path)

    @pytest.mark.parametrize(
        "damage", [break_head, corrupt_index], ids=["bad-head", "corrupt-index"]
    )
    def test_purge_refuses_and_keeps_tracked_files(
        self, tmp_path: Path, damage: Callable[[Path], Path]
    ) -> None:
        repo = damage(_repo_with_tracked_local_state(tmp_path / "repo"))
        tracked = repo / ".punt-labs" / "local" / "vox" / "notes.md"

        with pytest.raises(GitError, match=git_failure(repo, "ls-files")):
            RepoEnablements(repo, INSTALLERS).scoped("local").purge()

        assert tracked.read_text(encoding="utf-8") == "keep me\n"

    def test_purge_still_refuses_tracked_files_in_a_healthy_repo(
        self, tmp_path: Path
    ) -> None:
        repo = _repo_with_tracked_local_state(tmp_path / "repo")
        with pytest.raises(ValueError, match="contains git-tracked file"):
            RepoEnablements(repo, INSTALLERS).scoped("local").purge()

    @pytest.mark.parametrize("ignorecase", [False, True])
    @pytest.mark.parametrize(
        "variable",
        [
            "GIT_LITERAL_PATHSPECS",
            "GIT_GLOB_PATHSPECS",
            "GIT_NOGLOB_PATHSPECS",
            "GIT_ICASE_PATHSPECS",
        ],
    )
    def test_the_callers_pathspec_settings_cannot_hide_a_tracked_file(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        variable: str,
        ignorecase: bool,
    ) -> None:
        """How the guard's paths are read is the guard's choice, not the caller's.

        Whatever ``core.ignorecase`` says, ``NOTES.md`` is never answered
        untracked beside a tracked ``notes.md``: the setting is configuration,
        not the disk, so the guard refuses and names the tracked spelling.
        """
        repo = _repo_with_tracked_local_state(tmp_path / "repo")
        git(repo, "config", "core.ignorecase", str(ignorecase).lower())
        tracked = repo / ".punt-labs" / "local" / "vox" / "notes.md"
        monkeypatch.setenv(variable, "1")
        guard = PersonalTargetGuard(repo)

        assert guard.is_tracked(tracked)
        with pytest.raises(ValueError, match=r"as '\.punt-labs/local/vox/notes\.md'"):
            guard.is_tracked(tracked.with_name("NOTES.md"))
        with pytest.raises(ValueError, match="contains git-tracked file"):
            guard.verify_dir_untracked(tracked.parent)
        with pytest.raises(ValueError, match="contains git-tracked file"):
            RepoEnablements(repo, INSTALLERS).scoped("local").purge()
        assert tracked.read_text(encoding="utf-8") == "keep me\n"

    def test_purge_refuses_files_a_submodule_tracks(
        self, parent_with_submodule: Path
    ) -> None:
        """The parent's ignore rule says nothing about files its submodule tracks."""
        vox = parent_with_submodule / ".punt-labs" / "local" / "vox"
        (vox / "notes.md").write_text("edited, not staged\n", encoding="utf-8")

        with pytest.raises(ValueError, match="another repository"):
            RepoEnablements(parent_with_submodule, INSTALLERS).scoped("local").purge()

        assert (vox / "enabled").is_file()
        assert (vox / "notes.md").read_text(encoding="utf-8") == "edited, not staged\n"

    def test_purge_refuses_a_repository_nested_below_the_directory(
        self, tmp_path: Path
    ) -> None:
        """A repository under the purged directory is someone's work, not vox's."""
        repo = init_repo(tmp_path / "repo")
        VoxGitignore(repo).ensure()
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()
        vox = repo / ".punt-labs" / "local" / "vox"
        inner = init_repo(vox / "deep" / "inner")
        (inner / "work.txt").write_text("unpushed\n", encoding="utf-8")

        with pytest.raises(ValueError, match="another repository") as refusal:
            RepoEnablements(repo, INSTALLERS).scoped("local").purge()

        assert str(inner) in str(refusal.value)
        assert (inner / ".git").is_dir()
        assert (inner / "work.txt").read_text(encoding="utf-8") == "unpushed\n"
        assert (vox / "enabled").is_file()

    def test_purge_refuses_an_unreadable_directory_before_changing_anything(
        self, tmp_path: Path
    ) -> None:
        """A directory purge cannot search could hide a repository; nothing moves."""
        repo = init_repo(tmp_path / "repo")
        VoxGitignore(repo).ensure()
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()
        vox = repo / ".punt-labs" / "local" / "vox"
        sealed = vox / "sealed"
        sealed.mkdir()
        before = sorted(vox.rglob("*"))
        claude_local = (repo / "CLAUDE.local.md").read_text(encoding="utf-8")

        sealed.chmod(0)
        try:
            with pytest.raises(ValueError, match="cannot read") as refusal:
                RepoEnablements(repo, INSTALLERS).scoped("local").purge()
        finally:
            sealed.chmod(0o755)

        assert str(sealed) in str(refusal.value)
        assert sorted(vox.rglob("*")) == before
        assert (repo / "CLAUDE.local.md").read_text(encoding="utf-8") == claude_local
        assert EnablementState.resolve(repo).on


@pytest.mark.subprocess
def test_lock_files_are_ignored_even_when_the_repo_already_ignores_the_targets(
    tmp_path: Path,
) -> None:
    """Nothing vox creates beside a personal file is left for ``git add -A``.

    The repository's own rules cover every personal target, so vox has no
    reason to add rules for them.  The lock files it creates beside two of
    them need the rule all the same.
    """
    repo = init_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(
        ".punt-labs/local/\nCLAUDE.local.md\n.claude/settings.local.json\n",
        encoding="utf-8",
    )
    commit_all(repo)

    RepoEnablements(repo, INSTALLERS).scoped("local").enable()

    assert (repo / ".CLAUDE.local.md.punt-import.lock").exists()
    assert _porcelain(repo) == ""
    git(repo, "add", "-A")
    assert git(repo, "diff", "--cached", "--name-only") == ""

    RepoEnablements(repo, INSTALLERS).scoped("local").disable()
    assert _porcelain(repo) == ""


@pytest.mark.subprocess
def test_a_lock_only_repair_hides_nothing_but_the_locks(tmp_path: Path) -> None:
    """Covering the locks does not bring in the rest of the personal baseline.

    The baseline's ``.punt-labs/**/*.local.*`` would hide an example file a
    developer means to commit.
    """
    repo = init_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(
        ".punt-labs/local/\nCLAUDE.local.md\n.claude/settings.local.json\n",
        encoding="utf-8",
    )
    example = repo / ".punt-labs" / "vox" / "settings.local.example"
    example.parent.mkdir(parents=True)
    example.write_text("provider: say\n", encoding="utf-8")

    RepoEnablements(repo, INSTALLERS).scoped("local").enable()

    assert _porcelain(repo).splitlines() == [
        "?? .gitignore",
        "?? .punt-labs/vox/settings.local.example",
    ]


@pytest.mark.subprocess
def test_a_lock_only_repair_on_disable_hides_nothing_but_the_locks(
    tmp_path: Path,
) -> None:
    """Disable covers the locks of files it rewrites, and only the locks.

    The lock rules are removed after enable, so both writers' locks are visible
    to Git again when disable rewrites the import and the settings.
    """
    repo = init_repo(tmp_path / "repo")
    (repo / ".gitignore").write_text(
        ".punt-labs/local/\nCLAUDE.local.md\n.claude/settings.local.json\n",
        encoding="utf-8",
    )
    example = repo / ".punt-labs" / "vox" / "settings.local.example"
    example.parent.mkdir(parents=True)
    example.write_text("provider: say\n", encoding="utf-8")
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    exclude = repo / ".git" / "info" / "exclude"
    exclude.write_text("", encoding="utf-8")
    uncovered = _porcelain(repo)
    assert ".CLAUDE.local.md.punt-import.lock" in uncovered

    RepoEnablements(repo, INSTALLERS).scoped("local").disable()

    assert _porcelain(repo).splitlines() == [
        "?? .gitignore",
        "?? .punt-labs/vox/settings.local.example",
    ]


@pytest.mark.subprocess
def test_local_enable_refuses_when_target_is_tracked(tmp_path: Path) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    local_claude = repo / "CLAUDE.local.md"
    local_claude.write_text("# accidentally tracked\n", encoding="utf-8")
    _git(repo, "add", "-f", "CLAUDE.local.md")
    _git(repo, "commit", "-m", "track local file", "--quiet")

    with pytest.raises(ValueError, match="tracked in git"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()


# ---------------------------------------------------------------------------
# Effective state precedence, local override, and committed opt-out
# ---------------------------------------------------------------------------


@pytest.mark.subprocess
def test_effective_state_precedence_and_deciding_files(tmp_path: Path) -> None:
    repo = _init_repo_with_baseline(tmp_path)

    # 6. Absent
    st = EnablementState.resolve(repo)
    assert not st.on
    assert st.status == "absent"
    assert st.deciding_file is None

    # 5. Dormant
    (repo / ".punt-labs" / "vox").mkdir(parents=True)
    st = EnablementState.resolve(repo)
    assert not st.on
    assert st.status == "dormant"

    # 4. Local enabled
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    st = EnablementState.resolve(repo)
    assert st.on
    assert st.status == "enabled_local"
    assert st.deciding_file == repo / ".punt-labs" / "local" / "vox" / "enabled"

    # 3. Project enabled takes precedence as deciding file
    RepoEnablements(repo, INSTALLERS).scoped("project").enable()
    st = EnablementState.resolve(repo)
    assert st.on
    assert st.status == "enabled_project"
    assert st.deciding_file == repo / ".punt-labs" / "vox" / "enabled"

    # 2. Local disable overrides project enablement; shared guide still loads
    st = RepoEnablements(repo, INSTALLERS).scoped("local").disable()
    assert not st.on
    assert st.status == "disabled_local"
    assert st.deciding_file == repo / ".punt-labs" / "local" / "vox" / "disabled"
    assert st.shared_guide_loads is True
    assert (repo / ".punt-labs" / "vox" / "enabled").is_file()

    # Re-enabling locally clears the local disabled marker
    st = RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    assert st.on
    assert not (repo / ".punt-labs" / "local" / "vox" / "disabled").exists()

    # 1. Committed opt-out overrides everything
    st = RepoEnablements(repo, INSTALLERS).scoped("project").disable(opt_out=True)
    assert not st.on
    assert st.status == "opted_out"
    assert st.deciding_file == repo / ".punt-labs" / "vox" / "opt-out"

    # Both local and project enable refuse under opt-out
    with pytest.raises(ValueError, match="opt-out"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    with pytest.raises(ValueError, match="opt-out"):
        RepoEnablements(repo, INSTALLERS).scoped("project").enable()

    # --clear-opt-out clears opt-out and enables project scope
    st = RepoEnablements(repo, INSTALLERS).scoped("project").enable(clear_opt_out=True)
    assert st.on
    assert st.status == "enabled_project"
    assert not (repo / ".punt-labs" / "vox" / "opt-out").exists()


# ---------------------------------------------------------------------------
# Refresh-only guide deposit & byte-preserving no-op writes
# ---------------------------------------------------------------------------


def test_guide_deposit_is_refresh_only(tmp_path: Path) -> None:
    guide_path = tmp_path / ".punt-labs" / "vox" / "CLAUDE.md"
    guide = DepositedGuide(guide_path, tmp_path)

    # First deposit writes the packaged guide.
    assert guide.deposit() is True
    assert guide_path.is_file()

    # Pin custom content; ordinary enable/deposit must NOT overwrite it.
    pinned = "# pinned team version\n"
    guide_path.write_text(pinned, encoding="utf-8")
    assert guide.deposit() is False
    assert guide_path.read_text(encoding="utf-8") == pinned

    # Explicit refresh replaces it with the packaged asset.
    assert guide.deposit(refresh=True) is True
    assert guide_path.read_text(encoding="utf-8") != pinned
    # Second refresh with identical content is a no-op.
    assert guide.deposit(refresh=True) is False


def test_doctor_reports_effective_state_and_refresh_remediation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    _point_repo(monkeypatch, repo)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()

    guide_path = repo / ".punt-labs" / "local" / "vox" / "CLAUDE.md"
    guide_path.write_text("# drifted\n", encoding="utf-8")
    packaged = tmp_path / "packaged.md"
    packaged.write_text("# current\n", encoding="utf-8")
    monkeypatch.setattr(GuideStamp, "for_packaged_asset", lambda: GuideStamp(packaged))

    rows = GuideFiles(INSTALLERS).check()
    assert len(rows) == 3
    assert "enabled_local" in rows[0].message
    assert ".punt-labs/local/vox/enabled" in rows[0].message
    assert "vox enable --refresh" in rows[1].message
    assert "import line: present in CLAUDE.local.md" in rows[2].message


# ---------------------------------------------------------------------------
# Sorted insertion & reversed enable order parity (TED-25)
# ---------------------------------------------------------------------------


def test_claude_md_sorted_insertion_reversed_order_parity(tmp_path: Path) -> None:
    repo_a = tmp_path / "a"
    repo_b = tmp_path / "b"
    repo_a.mkdir()
    repo_b.mkdir()
    header = "# Project\n\nCustom prose.\n"
    (repo_a / "CLAUDE.md").write_text(header, encoding="utf-8")
    (repo_b / "CLAUDE.md").write_text(header, encoding="utf-8")

    ethos = "@.punt-labs/ethos/CLAUDE.md"
    vox = "@.punt-labs/vox/CLAUDE.md"

    # Order A: ethos then vox
    ClaudeMdImport(repo_a / "CLAUDE.md", ethos).register()
    ClaudeMdImport(repo_a / "CLAUDE.md", vox).register()

    # Order B: vox then ethos
    ClaudeMdImport(repo_b / "CLAUDE.md", vox).register()
    ClaudeMdImport(repo_b / "CLAUDE.md", ethos).register()

    assert (repo_a / "CLAUDE.md").read_bytes() == (repo_b / "CLAUDE.md").read_bytes()
    lines = (repo_a / "CLAUDE.md").read_text(encoding="utf-8").splitlines()
    assert lines.index(ethos) < lines.index(vox)
    assert lines[0] == "# Project"


def test_settings_sorted_insertion_reversed_order_parity(tmp_path: Path) -> None:
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    ethos_rules = {"allow": ("Bash(ethos:*)", "mcp__plugin_ethos__*")}
    vox_rules = {"allow": ("Bash(vox:*)", "mcp__plugin_vox_mic__*")}

    SettingsRegistration(a, rules=ethos_rules).register()
    SettingsRegistration(a, rules=vox_rules).register()

    SettingsRegistration(b, rules=vox_rules).register()
    SettingsRegistration(b, rules=ethos_rules).register()

    assert a.read_bytes() == b.read_bytes()
    assert json.loads(a.read_text())["permissions"]["allow"] == [
        "Bash(ethos:*)",
        "Bash(vox:*)",
        "mcp__plugin_ethos__*",
        "mcp__plugin_vox_mic__*",
    ]


# ---------------------------------------------------------------------------
# Shell hook effective-state gate (TED-24)
# ---------------------------------------------------------------------------


def _run_hook_gate(repo: Path) -> int:
    script = f'source "{_HOOKS_DIR / "repo-root.sh"}" && vox_hook_is_enabled "{repo}"'
    res = subprocess.run([BASH, "-c", script], check=False)
    return res.returncode


@pytest.mark.subprocess
def test_shell_hook_effective_state_gate(tmp_path: Path) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    assert _run_hook_gate(repo) != 0

    # Local enable -> on
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    assert _run_hook_gate(repo) == 0

    # Project enable + local disable -> off
    RepoEnablements(repo, INSTALLERS).scoped("project").enable()
    RepoEnablements(repo, INSTALLERS).scoped("local").disable()
    assert _run_hook_gate(repo) != 0

    # Local re-enable -> on
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    assert _run_hook_gate(repo) == 0

    # Opt-out -> off
    RepoEnablements(repo, INSTALLERS).scoped("project").disable(opt_out=True)
    assert _run_hook_gate(repo) != 0


# ---------------------------------------------------------------------------
# Dormant MCP tools when repo is off (TED-24)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_tools_dormant_when_repo_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    _point_repo(monkeypatch, repo)

    # Repo is absent (off): calling a normal tool like `voice` returns dormant JSON.
    # The call goes through a real MCP client session, which checks the reply
    # against the tool's declared output schema.
    async with Client(mcp) as client:
        raw = await client.call_tool_mcp("voice", {})
    assert not raw.is_error, raw.content
    [block] = raw.content
    assert isinstance(block, TextContent)
    payload = json.loads(block.text)
    assert raw.structured_content == {"result": block.text}
    assert payload["enabled"] is False
    assert payload["status"] == "absent"
    assert "vox enable" in payload["error"]

    # `enablement` remains callable while off and can turn local scope on.
    def _factory(scope: EnablementScope = "local") -> RepoEnablement:
        return RepoEnablements(repo, INSTALLERS).scoped(scope)

    tool = EnablementTool(_factory)
    reply = json.loads(tool.dispatch("enable"))
    assert reply["enabled"] is True
    assert reply["scope"] == "local"
    assert reply["status"] == "enabled_local"


def test_freshly_enabled_repo_defaults_notify_yes_without_config_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ConfigStore(None).read() in a freshly enabled repo defaults notify='y'."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    _point_repo(monkeypatch, repo)
    # No config file anywhere: the walk finds none, so the store falls back to
    # the global dir and reads this repo's enablement from the working directory.
    monkeypatch.setattr(
        "punt_vox.core.dirs.find_config_dir", MagicMock(return_value=None)
    )
    monkeypatch.chdir(repo)

    cfg = ConfigStore(None).read()
    assert cfg.notify == "y"
    assert not (repo / ".punt-labs" / "vox" / "vox.md").exists()
    assert not (repo / ".punt-labs" / "vox" / "vox.local.md").exists()


@pytest.mark.subprocess
def test_local_disable_succeeds_when_only_local_dir_is_ignored(
    tmp_path: Path,
) -> None:
    """Local disable only verifies targets it touches (e.g. local/vox/disabled)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--template=")
    (repo / ".gitignore").write_text(".punt-labs/local/\n", encoding="utf-8")
    (repo / ".punt-labs" / "vox").mkdir(parents=True)
    (repo / ".punt-labs" / "vox" / "enabled").write_text("on\n", encoding="utf-8")

    state = RepoEnablements(repo, INSTALLERS).scoped("local").disable()
    assert state.on is False
    assert state.status == "disabled_local"
    assert (repo / ".punt-labs" / "local" / "vox" / "disabled").exists()


def test_purge_refuses_symlinked_punt_labs_ancestor(tmp_path: Path) -> None:
    """Purge refuses when .punt-labs is a symlink pointing outside the repo."""
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    (outside / "vox").mkdir(parents=True)
    (outside / "vox" / "sentinel.txt").write_text("keep\n", encoding="utf-8")
    (outside / "vox" / "enabled").write_text("on\n", encoding="utf-8")
    (repo / ".punt-labs").symlink_to(outside)

    with pytest.raises(ValueError, match="symlinked or external"):
        RepoEnablements(repo, INSTALLERS).scoped("project").purge()
    assert (outside / "vox" / "sentinel.txt").exists()
    assert (outside / "vox" / "enabled").exists()


@pytest.mark.subprocess
def test_enabled_dir_resolves_for_freshly_enabled_repo_without_config(
    tmp_path: Path,
) -> None:
    """Hooks resolve default config dir on freshly enabled repo without vox.md."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("local").enable()
    sub = repo / "sub"
    sub.mkdir()
    resolved = ConfigStore.enabled_dir(sub)
    assert resolved == repo / ".punt-labs" / "vox"
    assert ConfigStore(resolved).read().notify == "y"


@pytest.mark.subprocess
def test_local_purge_on_project_enabled_repo_keeps_disabled_marker(
    tmp_path: Path,
) -> None:
    """Local purge keeps local/vox/disabled so project-enabled vox stays off."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("project").enable()
    extra = repo / ".punt-labs" / "local" / "vox" / "extra.txt"
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text("remove me\n", encoding="utf-8")

    state = RepoEnablements(repo, INSTALLERS).scoped("local").purge()
    assert state.on is False
    assert state.status == "disabled_local"
    assert (repo / ".punt-labs" / "local" / "vox" / "disabled").exists()
    assert not extra.exists()


@pytest.mark.subprocess
def test_local_purge_refuses_git_tracked_file_under_local_dir(
    tmp_path: Path,
) -> None:
    """Local purge refuses if any file under .punt-labs/local/vox is tracked."""
    repo = _init_repo_with_baseline(tmp_path)
    tracked = repo / ".punt-labs" / "local" / "vox" / "tracked.txt"
    tracked.parent.mkdir(parents=True, exist_ok=True)
    tracked.write_text("keep\n", encoding="utf-8")
    _git(repo, "add", "-f", str(tracked))

    with pytest.raises(ValueError, match="git-tracked"):
        RepoEnablements(repo, INSTALLERS).scoped("local").purge()
    assert tracked.exists()


@pytest.mark.subprocess
def test_failed_clear_opt_out_keeps_opt_out_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If project enable fails during --clear-opt-out, opt-out stays in place."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("project").disable(opt_out=True)

    def _boom(_self: RepoEnablement, *, refresh: bool) -> None:
        del refresh
        msg = "simulated setup failure"
        raise OSError(msg)

    monkeypatch.setattr(RepoEnablement, "_enable_project", _boom)
    with pytest.raises(OSError, match="simulated setup failure"):
        RepoEnablements(repo, INSTALLERS).scoped("project").enable(clear_opt_out=True)
    assert (repo / ".punt-labs" / "vox" / "opt-out").exists()
    assert EnablementState.resolve(repo).status == "opted_out"


@pytest.mark.subprocess
def test_local_refresh_on_project_enabled_repo_raises(tmp_path: Path) -> None:
    """Local --refresh refuses when shared project guide is active."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("project").enable()
    with pytest.raises(ValueError, match="--scope project --refresh"):
        RepoEnablements(repo, INSTALLERS).scoped("local").enable(refresh=True)


@pytest.mark.subprocess
def test_personal_write_skips_gitignore_when_already_ignored(tmp_path: Path) -> None:
    """Personal setting write does not dirty .gitignore if exclude covers it."""
    from punt_vox.core.config_target import InheritedConfig

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--template=")
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text(".punt-labs/**/*.local.*\n", encoding="utf-8")
    gitignore = repo / ".gitignore"
    gitignore.write_text("build/\n", encoding="utf-8")

    InheritedConfig(None).seed(repo, repo / ".punt-labs" / "vox")
    assert gitignore.read_text(encoding="utf-8") == "build/\n"


@pytest.mark.subprocess
def test_local_disable_leaves_no_lockfiles_for_absent_targets(tmp_path: Path) -> None:
    """Local disable skips prune/deregister when CLAUDE.local.md/settings absent."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--quiet", "--template=")
    (repo / ".gitignore").write_text(".punt-labs/local/\n", encoding="utf-8")
    (repo / ".punt-labs" / "vox").mkdir(parents=True)
    (repo / ".punt-labs" / "vox" / "enabled").write_text("on\n", encoding="utf-8")

    RepoEnablements(repo, INSTALLERS).scoped("local").disable()
    assert not (repo / ".CLAUDE.local.md.punt-import.lock").exists()
    assert not (repo / ".claude").exists()


@pytest.mark.subprocess
def test_doctor_reports_shared_guide_still_loads_when_locally_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doctor reports shared_guide_loads when locally disabled on project repo."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablements(repo, INSTALLERS).scoped("project").enable()
    RepoEnablements(repo, INSTALLERS).scoped("local").disable()

    monkeypatch.chdir(repo)
    results = GuideFiles(INSTALLERS).check()
    messages = [r.message for r in results]
    assert any("shared guide still loads" in m for m in messages)


@pytest.mark.subprocess
def test_nested_enabled_repo_inheriting_disabled_outer_config_defaults_notify_y(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nested enabled repo inheriting outer disabled config defaults notify to y."""
    outer_dir = tmp_path / "outer"
    outer_dir.mkdir()
    outer = _init_repo_with_baseline(outer_dir)
    outer_cfg = outer / ".punt-labs" / "vox"
    outer_cfg.mkdir(parents=True, exist_ok=True)
    (outer_cfg / "vox.md").write_text("---\n---\n", encoding="utf-8")

    nested_dir = outer / "nested"
    nested_dir.mkdir()
    nested = _init_repo_with_baseline(nested_dir)
    RepoEnablements(nested, INSTALLERS).scoped("local").enable()
    monkeypatch.chdir(nested)
    assert ConfigStore(outer_cfg).read().notify == "y"
