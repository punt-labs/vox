"""Acceptance tests for the amended Punt Labs tool-enable-disable standard.

Covers:
- Default local scope vs explicit ``--scope project`` (CLI & MCP)
- PersonalTargetGuard refusing untracked/unignored local targets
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
import os
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from _git_sandbox import (
    break_head,
    commit_all,
    corrupt_index,
    git,
    git_failure,
    init_repo,
    repo_with_bad_head,
    repo_with_corrupt_index,
    stale_gitfile,
)
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.atomic_file import AtomicFile
from punt_vox.claude_md import ClaudeMdImport
from punt_vox.config import ConfigStore
from punt_vox.deposited_files import DepositedGuide
from punt_vox.doctor_guide import GuideCheck
from punt_vox.enablement import RepoEnablement
from punt_vox.enablement_state import EnablementScope, EnablementState
from punt_vox.gitignore_entry import VoxGitignore
from punt_vox.guide_stamp import GuideStamp
from punt_vox.ignore_text import IgnoreText
from punt_vox.personal_target_guard import PersonalTargetGuard
from punt_vox.regular_text_file import RegularTextFile
from punt_vox.rooted_git import GitError
from punt_vox.server import mcp
from punt_vox.server_enablement import EnablementTool
from punt_vox.settings_registration import SettingsRegistration
from punt_vox.sibling_lock import SiblingLock

_HOOKS_DIR = Path(__file__).resolve().parent.parent / "plugin" / "hooks"


_git = git


def _init_repo_with_baseline(tmp_path: Path) -> Path:
    """Create a real git repo with the TED-20 gitignore baseline committed."""
    _git(tmp_path, "init", "--quiet", "--template=")
    _git(tmp_path, "config", "user.email", "test@punt-labs.com")
    _git(tmp_path, "config", "user.name", "Test")
    VoxGitignore(tmp_path).ensure()
    _git(tmp_path, "add", ".gitignore")
    _git(tmp_path, "commit", "-m", "Add gitignore baseline", "--quiet")
    return tmp_path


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

    monkeypatch.setattr("punt_vox.enablement.find_repo_root", _fake_root)
    monkeypatch.setattr("punt_vox.enablement_state.find_repo_root", _fake_root)
    monkeypatch.setattr("punt_vox.doctor_guide.find_repo_root", _fake_root)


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
def test_local_enable_auto_excludes_when_gitignore_baseline_missing(
    tmp_path: Path,
) -> None:
    """Bare local enable works in any git repo via .git/info/exclude with clean git."""
    _git(tmp_path, "init", "--quiet", "--template=")
    state = RepoEnablement.for_repo(tmp_path, scope="local").enable()
    assert state.on is True
    assert state.status == "enabled_local"
    assert (tmp_path / ".punt-labs" / "local" / "vox" / "enabled").exists()
    assert not (tmp_path / ".gitignore").exists()
    assert _porcelain(tmp_path) == ""
    exclude = (tmp_path / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert ".punt-labs/local/" in exclude
    assert "CLAUDE.local.md" in exclude


@pytest.mark.subprocess
def test_guard_never_consults_or_edits_an_enclosing_repository(
    tmp_path: Path,
) -> None:
    """A root git rejects is not vouched for by the checkout around it."""
    _git(tmp_path, "init", "--quiet", "--template=")
    inner = tmp_path / "inner"
    (inner / ".git").mkdir(parents=True)
    target = inner / ".punt-labs" / "local" / "vox" / "enabled"

    with pytest.raises(GitError, match=git_failure(inner, "ls-files")):
        PersonalTargetGuard(inner).verify(target)
    assert not (tmp_path / ".git" / "info" / "exclude").exists()


@pytest.mark.subprocess
@pytest.mark.parametrize("existing", [None, "*.log\n"], ids=["absent", "present"])
def test_verify_never_writes_an_enclosing_repositorys_info_exclude(
    tmp_path: Path, existing: str | None
) -> None:
    """A root that is not a valid repository leaves the repo around it untouched.

    The guard adds vox's rules to ``info/exclude`` when a target is not yet
    ignored.  That file must be the bound root's own, never the one git finds
    by walking up to the checkout that happens to contain the root.
    """
    outer = tmp_path / "outer"
    outer.mkdir()
    _git(outer, "init", "--quiet", "--template=")
    exclude = outer / ".git" / "info" / "exclude"
    if existing is not None:
        exclude.parent.mkdir()
        exclude.write_text(existing, encoding="utf-8")
    inner = outer / "inner"
    (inner / ".git").mkdir(parents=True)

    # The file is checked before the refusal, so a write shows up as the failure
    # even when the write is what made the guard accept the target.
    refusal = ""
    try:
        PersonalTargetGuard(inner).verify(inner / "CLAUDE.local.md")
    except ValueError as exc:
        refusal = str(exc)

    written = exclude.read_text(encoding="utf-8") if exclude.exists() else None
    assert written == existing
    assert git_failure(inner, "ls-files").search(refusal)


@pytest.mark.subprocess
def test_verify_never_writes_the_info_exclude_the_environment_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``GIT_DIR`` in the caller's environment does not redirect the guard."""
    outer = tmp_path / "outer"
    outer.mkdir()
    _git(outer, "init", "--quiet", "--template=")
    inner = outer / "inner"
    (inner / ".git").mkdir(parents=True)
    monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(outer))

    refusal = ""
    try:
        PersonalTargetGuard(inner).verify(inner / "CLAUDE.local.md")
    except ValueError as exc:
        refusal = str(exc)

    assert not (outer / ".git" / "info" / "exclude").exists()
    assert git_failure(inner, "ls-files").search(refusal)


@pytest.mark.subprocess
def test_is_ignored_follows_a_symlink_on_the_way_to_the_repository(
    tmp_path: Path,
) -> None:
    """A caller that reached the repo through a link gets git's real answer."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo_with_baseline(repo)
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)

    guard = PersonalTargetGuard(link)

    assert guard.is_ignored(link / ".punt-labs" / "vox" / "vox.local.md")
    assert not guard.is_ignored(link / "README.md")
    assert not guard.is_ignored(tmp_path / "elsewhere" / "vox.local.md")


@pytest.mark.subprocess
class TestExcludeWrite:
    """How the guard leaves ``.git/info/exclude`` when it adds vox's rules."""

    @pytest.fixture
    def exclude(self, tmp_path: Path) -> Path:
        _git(tmp_path, "init", "--quiet", "--template=")
        return tmp_path / ".git" / "info" / "exclude"

    @staticmethod
    def _add_rules(repo: Path) -> None:
        PersonalTargetGuard(repo).verify(repo / "CLAUDE.local.md")

    @pytest.fixture
    def umask(self) -> Iterator[Callable[[int], int]]:
        """Let one test set the process umask, then put the old one back."""
        before = os.umask(0o022)
        try:
            yield os.umask
        finally:
            os.umask(before)

    @pytest.mark.parametrize(
        ("mask", "mode"), [(0o022, 0o644), (0o077, 0o600), (0o002, 0o664)]
    )
    def test_a_new_file_gets_the_mode_the_umask_gives_gits_own_files(
        self,
        tmp_path: Path,
        exclude: Path,
        umask: Callable[[int], int],
        mask: int,
        mode: int,
    ) -> None:
        umask(mask)
        self._add_rules(tmp_path)
        assert exclude.stat().st_mode & 0o777 == mode
        # Git's own new file under the same umask is the oracle.
        (tmp_path / "tracked.txt").write_text("x\n", encoding="utf-8")
        git(tmp_path, "add", "tracked.txt")
        assert (tmp_path / ".git" / "index").stat().st_mode & 0o777 == mode

    @pytest.mark.parametrize("mode", [0o600, 0o664])
    def test_an_existing_file_keeps_its_mode(
        self, tmp_path: Path, exclude: Path, mode: int
    ) -> None:
        exclude.parent.mkdir()
        exclude.write_text("*.log\n", encoding="utf-8")
        exclude.chmod(mode)
        self._add_rules(tmp_path)
        assert exclude.stat().st_mode & 0o777 == mode
        assert "CLAUDE.local.md" in exclude.read_text(encoding="utf-8")

    def test_a_read_only_file_lacking_the_rules_gains_them_and_stays_read_only(
        self, tmp_path: Path, exclude: Path
    ) -> None:
        exclude.parent.mkdir()
        exclude.write_text("*.log\n", encoding="utf-8")
        exclude.chmod(0o444)
        self._add_rules(tmp_path)
        assert exclude.stat().st_mode & 0o777 == 0o444
        rules = exclude.read_text(encoding="utf-8").splitlines()
        assert rules[0] == "*.log"
        assert "CLAUDE.local.md" in rules

    def test_a_link_planted_after_the_file_was_read_is_never_written_through(
        self, tmp_path: Path, exclude: Path
    ) -> None:
        """The refusal holds through the write, not only at the first check."""
        outside = tmp_path / "outside.txt"
        outside.write_text("not vox's file\n", encoding="utf-8")
        exclude.parent.mkdir()
        exclude.write_text("*.log\n", encoding="utf-8")
        with_rules = IgnoreText.with_rules

        def plant_then_merge(text: IgnoreText, rules: tuple[str, ...]) -> str:
            exclude.unlink()
            exclude.symlink_to(outside)
            return with_rules(text, rules)

        with (
            patch.object(IgnoreText, "with_rules", plant_then_merge),
            pytest.raises(ValueError, match="symlink") as refusal,
        ):
            self._add_rules(tmp_path)

        assert outside.read_text(encoding="utf-8") == "not vox's file\n"
        assert str(exclude) in str(refusal.value)

    def test_a_link_planted_before_the_file_is_opened_is_never_read_or_created(
        self, tmp_path: Path, exclude: Path
    ) -> None:
        """A dangling link is not followed to create its target either."""
        outside = tmp_path / "not-yet-there.txt"
        for_exclude = VoxGitignore.for_exclude

        def plant_then_open(path: Path) -> VoxGitignore:
            path.parent.mkdir(exist_ok=True)
            path.unlink(missing_ok=True)
            path.symlink_to(outside)
            return for_exclude(path)

        with (
            patch.object(VoxGitignore, "for_exclude", plant_then_open),
            pytest.raises(ValueError, match="symlink"),
        ):
            self._add_rules(tmp_path)

        assert not outside.exists()

    def test_an_unwritable_info_directory_is_reported_as_the_action_that_failed(
        self, tmp_path: Path, exclude: Path
    ) -> None:
        exclude.parent.mkdir()
        exclude.parent.chmod(0o555)
        try:
            with pytest.raises(ValueError, match="cannot add ignore rules") as refusal:
                self._add_rules(tmp_path)
        finally:
            exclude.parent.chmod(0o755)
        assert not isinstance(refusal.value, OSError)
        assert str(exclude) in str(refusal.value)
        cause = refusal.value.__cause__
        assert isinstance(cause, PermissionError)
        assert str(cause) in str(refusal.value)

    def test_a_rule_another_writer_adds_mid_write_is_not_lost(
        self, tmp_path: Path, exclude: Path
    ) -> None:
        """Two writers adding different rules to one file both land.

        The guard is held between reading the file and replacing it.  A
        second writer that takes the file's sibling lock, as every punt tool
        does, then adds its own rule.  Unserialized, the second writer
        finishes inside that window and the guard's replace discards its rule.
        """
        exclude.parent.mkdir()
        exclude.write_text("*.log\n", encoding="utf-8")
        has_read = threading.Event()
        may_replace = threading.Event()
        held: list[str] = []
        replace = RegularTextFile.replace

        def held_replace(file: RegularTextFile, text: str) -> None:
            held.append(text)
            has_read.set()
            may_replace.wait(5)
            replace(file, text)

        def add_another_rule() -> None:
            with SiblingLock(exclude).held():
                file = AtomicFile(exclude)
                file.replace(f"{file.read()}*.other\n")

        with patch.object(RegularTextFile, "replace", held_replace):
            vox = threading.Thread(target=self._add_rules, args=(tmp_path,))
            vox.start()
            assert has_read.wait(5)
            other = threading.Thread(target=add_another_rule)
            other.start()
            other.join(0.5)  # Long enough to finish when nothing serializes them.
            may_replace.set()
            vox.join(10)
            other.join(10)

        rules = exclude.read_text(encoding="utf-8").splitlines()
        assert "*.log" in rules
        assert "CLAUDE.local.md" in rules
        assert "*.other" in rules

    def test_existing_crlf_lines_are_kept_byte_for_byte(
        self, tmp_path: Path, exclude: Path
    ) -> None:
        exclude.parent.mkdir()
        exclude.write_bytes(b"*.log\r\nbuild/\r\n")
        self._add_rules(tmp_path)
        written = exclude.read_bytes()
        assert written.startswith(b"*.log\r\nbuild/\r\n.punt-labs/")
        assert written.endswith(b".*.punt-import.lock\r\n")
        assert written.count(b"\n") == written.count(b"\r\n")


def _repo_with_tracked_local_state(root: Path) -> Path:
    """Create a repo whose local vox directory holds a committed file."""
    repo = init_repo(root)
    tracked = repo / ".punt-labs" / "local" / "vox" / "notes.md"
    tracked.parent.mkdir(parents=True)
    tracked.write_text("keep me\n", encoding="utf-8")
    git(repo, "add", "-f", str(tracked))
    git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@punt-labs.com",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--quiet",
        "-m",
        "track local state",
    )
    return repo


@pytest.mark.subprocess
class TestGitCannotAnswer:
    """A git failure is never read as "untracked" or "not ignored"."""

    @pytest.mark.parametrize(
        "damage", [break_head, corrupt_index], ids=["bad-head", "corrupt-index"]
    )
    def test_purge_refuses_and_keeps_tracked_files(
        self, tmp_path: Path, damage: Callable[[Path], Path]
    ) -> None:
        repo = damage(_repo_with_tracked_local_state(tmp_path / "repo"))
        tracked = repo / ".punt-labs" / "local" / "vox" / "notes.md"

        with pytest.raises(GitError, match=git_failure(repo, "ls-files")):
            RepoEnablement.for_repo(repo, scope="local").purge()

        assert tracked.read_text(encoding="utf-8") == "keep me\n"

    def test_purge_still_refuses_tracked_files_in_a_healthy_repo(
        self, tmp_path: Path
    ) -> None:
        repo = _repo_with_tracked_local_state(tmp_path / "repo")
        with pytest.raises(ValueError, match="contains git-tracked file"):
            RepoEnablement.for_repo(repo, scope="local").purge()

    def test_brackets_in_a_path_are_not_a_pattern_for_tracked_neighbours(
        self, tmp_path: Path
    ) -> None:
        """A tracked file under ``app1`` says nothing about ``app[1]``."""
        repo = init_repo(tmp_path / "repo")
        tracked = repo / "app1" / "local" / "notes.md"
        tracked.parent.mkdir(parents=True)
        tracked.write_text("keep me\n", encoding="utf-8")
        commit_all(repo)
        VoxGitignore(repo).ensure()
        bracketed = repo / "app[1]" / "local"
        bracketed.mkdir(parents=True)
        guard = PersonalTargetGuard(repo)

        guard.verify_dir_untracked(bracketed)
        assert not guard.is_tracked(bracketed / "notes.md")
        assert guard.is_tracked(tracked)
        assert guard.is_ignored(repo / "app[1]" / "CLAUDE.local.md")
        with pytest.raises(ValueError, match="contains git-tracked file"):
            guard.verify_dir_untracked(tracked.parent)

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
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str
    ) -> None:
        """How the guard's paths are read is the guard's choice, not the caller's."""
        repo = _repo_with_tracked_local_state(tmp_path / "repo")
        tracked = repo / ".punt-labs" / "local" / "vox" / "notes.md"
        monkeypatch.setenv(variable, "1")
        guard = PersonalTargetGuard(repo)

        assert guard.is_tracked(tracked)
        assert not guard.is_tracked(tracked.with_name("NOTES.md"))
        with pytest.raises(ValueError, match="contains git-tracked file"):
            guard.verify_dir_untracked(tracked.parent)
        with pytest.raises(ValueError, match="contains git-tracked file"):
            RepoEnablement.for_repo(repo, scope="local").purge()
        assert tracked.read_text(encoding="utf-8") == "keep me\n"

    @pytest.fixture
    def parent_with_submodule(self, tmp_path: Path) -> Path:
        """A checkout whose ``.punt-labs`` is a submodule tracking local vox files.

        The parent's index holds one gitlink for the submodule, not its files,
        and the parent's ignore rules cover ``.punt-labs/local/``.
        """
        source = _repo_with_tracked_local_state(tmp_path / "source" / ".punt-labs")
        git(source, "mv", ".punt-labs/local", "local")
        (source / "local" / "vox" / "enabled").touch()
        commit_all(source)
        parent = init_repo(tmp_path / "parent")
        allow = ("-c", "protocol.file.allow=always")
        git(parent, *allow, "submodule", "add", "--quiet", str(source), ".punt-labs")
        VoxGitignore(parent).ensure()
        commit_all(parent)
        return parent

    def test_purge_refuses_files_a_submodule_tracks(
        self, parent_with_submodule: Path
    ) -> None:
        """The parent's ignore rule says nothing about files its submodule tracks."""
        vox = parent_with_submodule / ".punt-labs" / "local" / "vox"
        (vox / "notes.md").write_text("edited, not staged\n", encoding="utf-8")

        with pytest.raises(ValueError, match="another repository"):
            RepoEnablement.for_repo(parent_with_submodule, scope="local").purge()

        assert (vox / "enabled").is_file()
        assert (vox / "notes.md").read_text(encoding="utf-8") == "edited, not staged\n"

    def test_the_guard_never_vouches_for_a_path_inside_a_submodule(
        self, parent_with_submodule: Path
    ) -> None:
        vox = parent_with_submodule / ".punt-labs" / "local" / "vox"
        guard = PersonalTargetGuard(parent_with_submodule)
        refusal = "another repository"

        with pytest.raises(ValueError, match=refusal) as refused:
            guard.verify(vox / "enabled")
        assert str(parent_with_submodule / ".punt-labs") in str(refused.value)
        with pytest.raises(ValueError, match=refusal):
            guard.verify_dir_untracked(vox)
        with pytest.raises(ValueError, match=refusal):
            guard.is_ignored(vox / "enabled")
        with pytest.raises(ValueError, match=refusal):
            guard.is_tracked(vox / "notes.md")

    def test_purge_refuses_a_repository_nested_below_the_directory(
        self, tmp_path: Path
    ) -> None:
        """A repository under the purged directory is someone's work, not vox's."""
        repo = init_repo(tmp_path / "repo")
        VoxGitignore(repo).ensure()
        RepoEnablement.for_repo(repo, scope="local").enable()
        vox = repo / ".punt-labs" / "local" / "vox"
        inner = init_repo(vox / "deep" / "inner")
        (inner / "work.txt").write_text("unpushed\n", encoding="utf-8")

        with pytest.raises(ValueError, match="another repository") as refusal:
            RepoEnablement.for_repo(repo, scope="local").purge()

        assert str(inner) in str(refusal.value)
        assert (inner / ".git").is_dir()
        assert (inner / "work.txt").read_text(encoding="utf-8") == "unpushed\n"
        assert (vox / "enabled").is_file()

    def test_purge_refuses_a_gitfile_checkout_below_the_directory(
        self, tmp_path: Path
    ) -> None:
        """A ``.git`` file marks a checkout as surely as a ``.git`` directory."""
        repo = init_repo(tmp_path / "repo")
        vox = repo / ".punt-labs" / "local" / "vox"
        checkout = vox / "worktree"
        checkout.mkdir(parents=True)
        (checkout / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")

        with pytest.raises(ValueError, match="another repository") as refusal:
            PersonalTargetGuard(repo).verify_dir_untracked(vox)

        assert str(checkout) in str(refusal.value)

    def test_verify_dir_untracked_at_the_root_answers_for_the_root(
        self, tmp_path: Path
    ) -> None:
        repo = _repo_with_tracked_local_state(tmp_path / "repo")
        with pytest.raises(ValueError, match="contains git-tracked file"):
            PersonalTargetGuard(repo).verify_dir_untracked(repo)
        PersonalTargetGuard(init_repo(tmp_path / "empty")).verify_dir_untracked(
            tmp_path / "empty"
        )

    def test_a_repository_that_is_itself_a_submodule_is_served_as_usual(
        self, parent_with_submodule: Path
    ) -> None:
        """Asked from the submodule's own top, its files are its own to judge."""
        submodule = parent_with_submodule / ".punt-labs"
        guard = PersonalTargetGuard(submodule)

        assert guard.is_tracked(submodule / "local" / "vox" / "notes.md")
        assert not guard.is_ignored(submodule / "local" / "vox" / "notes.md")
        with pytest.raises(ValueError, match="contains git-tracked file"):
            guard.verify_dir_untracked(submodule / "local" / "vox")

    def test_verify_dir_untracked_reaches_the_repo_through_a_symlink(
        self, tmp_path: Path
    ) -> None:
        repo = _repo_with_tracked_local_state(tmp_path / "repo")
        link = tmp_path / "link"
        link.symlink_to(repo, target_is_directory=True)
        guard = PersonalTargetGuard(link)
        with pytest.raises(ValueError, match="contains git-tracked file"):
            guard.verify_dir_untracked(link / ".punt-labs" / "local" / "vox")
        with pytest.raises(ValueError, match="outside repo"):
            guard.verify_dir_untracked(tmp_path / "elsewhere")

    @pytest.mark.parametrize(
        "broken",
        [repo_with_bad_head, repo_with_corrupt_index, stale_gitfile],
        ids=["bad-head", "corrupt-index", "stale-gitfile"],
    )
    def test_verify_names_the_git_failure(
        self, tmp_path: Path, broken: Callable[[Path], Path]
    ) -> None:
        repo = broken(tmp_path / "repo")
        with pytest.raises(GitError, match=git_failure(repo, "ls-files")) as refusal:
            PersonalTargetGuard(repo).verify(repo / "CLAUDE.local.md")
        assert "not gitignored" not in str(refusal.value)

    def test_is_ignored_raises_rather_than_answer_no(self, tmp_path: Path) -> None:
        repo = break_head(init_repo(tmp_path / "repo"))
        with pytest.raises(GitError, match=git_failure(repo, "check-ignore")):
            PersonalTargetGuard(repo).is_ignored(repo / "CLAUDE.local.md")

    def test_verify_names_a_symlinked_info_exclude(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "repo")
        elsewhere = tmp_path / "shared-excludes"
        elsewhere.write_text("*.log\n", encoding="utf-8")
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir()
        exclude.symlink_to(elsewhere)

        with pytest.raises(ValueError, match="is a symlink") as refusal:
            PersonalTargetGuard(repo).verify(repo / "CLAUDE.local.md")

        assert str(exclude) in str(refusal.value)
        assert elsewhere.read_text(encoding="utf-8") == "*.log\n"

    def test_verify_names_a_path_through_a_symlinked_directory(
        self, tmp_path: Path
    ) -> None:
        repo = init_repo(tmp_path / "repo")
        (repo / "real").mkdir()
        (repo / "alias").symlink_to(repo / "real", target_is_directory=True)
        VoxGitignore(repo).ensure()

        with pytest.raises(GitError, match=git_failure(repo)) as refusal:
            PersonalTargetGuard(repo).verify(repo / "alias" / "CLAUDE.local.md")
        assert "not gitignored" not in str(refusal.value)

    def test_verify_names_an_info_exclude_that_is_not_utf8(
        self, tmp_path: Path
    ) -> None:
        repo = init_repo(tmp_path / "repo")
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir()
        exclude.write_bytes(b"caf\xe9/\n")

        with pytest.raises(ValueError, match="not valid UTF-8") as refusal:
            PersonalTargetGuard(repo).verify(repo / "CLAUDE.local.md")

        assert not isinstance(refusal.value, UnicodeDecodeError)
        assert str(exclude) in str(refusal.value)
        assert exclude.read_bytes() == b"caf\xe9/\n"


@pytest.mark.subprocess
class TestIsIgnoredWithASymlinkedLeaf:
    """The last path component is judged under its own name, as git judges it."""

    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        root = tmp_path / "repo"
        root.mkdir()
        _init_repo_with_baseline(root)
        (root / "README.md").write_text("readme\n", encoding="utf-8")
        (root / ".punt-labs" / "vox").mkdir(parents=True)
        return root

    def test_an_ignored_name_linked_to_an_unignored_file_is_ignored(
        self, repo: Path
    ) -> None:
        leaf = repo / ".punt-labs" / "vox" / "vox.local.md"
        leaf.symlink_to(repo / "README.md")
        assert PersonalTargetGuard(repo).is_ignored(leaf)

    def test_an_unignored_name_linked_to_an_ignored_file_is_not_ignored(
        self, repo: Path
    ) -> None:
        ignored = repo / ".punt-labs" / "vox" / "vox.local.md"
        ignored.write_text("---\n---\n", encoding="utf-8")
        leaf = repo / "notes.md"
        leaf.symlink_to(ignored)
        assert not PersonalTargetGuard(repo).is_ignored(leaf)

    def test_a_link_that_leaves_the_repo_is_still_judged_by_its_name(
        self, repo: Path, tmp_path: Path
    ) -> None:
        leaf = repo / ".punt-labs" / "vox" / "vox.local.md"
        leaf.symlink_to(tmp_path / "outside.md")
        assert PersonalTargetGuard(repo).is_ignored(leaf)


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

    RepoEnablement.for_repo(repo, scope="local").enable()

    assert (repo / ".CLAUDE.local.md.punt-import.lock").exists()
    assert _porcelain(repo) == ""
    git(repo, "add", "-A")
    assert git(repo, "diff", "--cached", "--name-only") == ""

    RepoEnablement.for_repo(repo, scope="local").disable()
    assert _porcelain(repo) == ""


@pytest.mark.subprocess
def test_local_enable_refuses_when_target_is_tracked(tmp_path: Path) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    local_claude = repo / "CLAUDE.local.md"
    local_claude.write_text("# accidentally tracked\n", encoding="utf-8")
    _git(repo, "add", "-f", "CLAUDE.local.md")
    _git(repo, "commit", "-m", "track local file", "--quiet")

    with pytest.raises(ValueError, match="tracked in git"):
        RepoEnablement.for_repo(repo, scope="local").enable()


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
    RepoEnablement.for_repo(repo, scope="local").enable()
    st = EnablementState.resolve(repo)
    assert st.on
    assert st.status == "enabled_local"
    assert st.deciding_file == repo / ".punt-labs" / "local" / "vox" / "enabled"

    # 3. Project enabled takes precedence as deciding file
    RepoEnablement.for_repo(repo, scope="project").enable()
    st = EnablementState.resolve(repo)
    assert st.on
    assert st.status == "enabled_project"
    assert st.deciding_file == repo / ".punt-labs" / "vox" / "enabled"

    # 2. Local disable overrides project enablement; shared guide still loads
    st = RepoEnablement.for_repo(repo, scope="local").disable()
    assert not st.on
    assert st.status == "disabled_local"
    assert st.deciding_file == repo / ".punt-labs" / "local" / "vox" / "disabled"
    assert st.shared_guide_loads is True
    assert (repo / ".punt-labs" / "vox" / "enabled").is_file()

    # Re-enabling locally clears the local disabled marker
    st = RepoEnablement.for_repo(repo, scope="local").enable()
    assert st.on
    assert not (repo / ".punt-labs" / "local" / "vox" / "disabled").exists()

    # 1. Committed opt-out overrides everything
    st = RepoEnablement.for_repo(repo, scope="project").disable(opt_out=True)
    assert not st.on
    assert st.status == "opted_out"
    assert st.deciding_file == repo / ".punt-labs" / "vox" / "opt-out"

    # Both local and project enable refuse under opt-out
    with pytest.raises(ValueError, match="opt-out"):
        RepoEnablement.for_repo(repo, scope="local").enable()
    with pytest.raises(ValueError, match="opt-out"):
        RepoEnablement.for_repo(repo, scope="project").enable()

    # --clear-opt-out clears opt-out and enables project scope
    st = RepoEnablement.for_repo(repo, scope="project").enable(clear_opt_out=True)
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
    RepoEnablement.for_repo(repo, scope="local").enable()

    guide_path = repo / ".punt-labs" / "local" / "vox" / "CLAUDE.md"
    guide_path.write_text("# drifted\n", encoding="utf-8")
    packaged = tmp_path / "packaged.md"
    packaged.write_text("# current\n", encoding="utf-8")
    monkeypatch.setattr(GuideStamp, "for_packaged_asset", lambda: GuideStamp(packaged))

    rows = GuideCheck().run()
    assert len(rows) == 2
    assert "enabled_local" in rows[0].message
    assert ".punt-labs/local/vox/enabled" in rows[0].message
    assert "vox enable --refresh" in rows[1].message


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
    res = subprocess.run(["bash", "-c", script], check=False)
    return res.returncode


@pytest.mark.subprocess
def test_shell_hook_effective_state_gate(tmp_path: Path) -> None:
    repo = _init_repo_with_baseline(tmp_path)
    assert _run_hook_gate(repo) != 0

    # Local enable -> on
    RepoEnablement.for_repo(repo, scope="local").enable()
    assert _run_hook_gate(repo) == 0

    # Project enable + local disable -> off
    RepoEnablement.for_repo(repo, scope="project").enable()
    RepoEnablement.for_repo(repo, scope="local").disable()
    assert _run_hook_gate(repo) != 0

    # Local re-enable -> on
    RepoEnablement.for_repo(repo, scope="local").enable()
    assert _run_hook_gate(repo) == 0

    # Opt-out -> off
    RepoEnablement.for_repo(repo, scope="project").disable(opt_out=True)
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
    raw = await mcp.call_tool("voice", {})
    assert isinstance(raw, list)
    assert len(raw) == 1
    payload = json.loads(getattr(raw[0], "text", ""))
    assert payload["enabled"] is False
    assert payload["status"] == "absent"
    assert "vox enable" in payload["error"]

    # `enablement` remains callable while off and can turn local scope on.
    def _factory(scope: EnablementScope = "local") -> RepoEnablement:
        return RepoEnablement.for_repo(repo, scope=scope)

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
    RepoEnablement.for_repo(repo, scope="local").enable()
    _point_repo(monkeypatch, repo)
    monkeypatch.setattr("punt_vox.config.DEFAULT_CONFIG_DIR", Path(".punt-labs/vox"))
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

    state = RepoEnablement.for_repo(repo, scope="local").disable()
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
        RepoEnablement.for_repo(repo, scope="project").purge()
    assert (outside / "vox" / "sentinel.txt").exists()
    assert (outside / "vox" / "enabled").exists()


@pytest.mark.subprocess
def test_enabled_dir_resolves_for_freshly_enabled_repo_without_config(
    tmp_path: Path,
) -> None:
    """Hooks resolve default config dir on freshly enabled repo without vox.md."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablement.for_repo(repo, scope="local").enable()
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
    RepoEnablement.for_repo(repo, scope="project").enable()
    extra = repo / ".punt-labs" / "local" / "vox" / "extra.txt"
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text("remove me\n", encoding="utf-8")

    state = RepoEnablement.for_repo(repo, scope="local").purge()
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
        RepoEnablement.for_repo(repo, scope="local").purge()
    assert tracked.exists()


@pytest.mark.subprocess
def test_failed_clear_opt_out_keeps_opt_out_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If project enable fails during --clear-opt-out, opt-out stays in place."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablement.for_repo(repo, scope="project").disable(opt_out=True)

    def _boom(_self: RepoEnablement, *, refresh: bool) -> None:
        del refresh
        msg = "simulated setup failure"
        raise OSError(msg)

    monkeypatch.setattr(RepoEnablement, "_enable_project", _boom)
    with pytest.raises(OSError, match="simulated setup failure"):
        RepoEnablement.for_repo(repo, scope="project").enable(clear_opt_out=True)
    assert (repo / ".punt-labs" / "vox" / "opt-out").exists()
    assert EnablementState.resolve(repo).status == "opted_out"


@pytest.mark.subprocess
def test_local_refresh_on_project_enabled_repo_raises(tmp_path: Path) -> None:
    """Local --refresh refuses when shared project guide is active."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablement.for_repo(repo, scope="project").enable()
    with pytest.raises(ValueError, match="--scope project --refresh"):
        RepoEnablement.for_repo(repo, scope="local").enable(refresh=True)


@pytest.mark.subprocess
def test_personal_write_skips_gitignore_when_already_ignored(tmp_path: Path) -> None:
    """Personal setting write does not dirty .gitignore if exclude covers it."""
    from punt_vox.config_seed import InheritedConfig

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

    RepoEnablement.for_repo(repo, scope="local").disable()
    assert not (repo / ".CLAUDE.local.md.punt-import.lock").exists()
    assert not (repo / ".claude").exists()


@pytest.mark.subprocess
def test_doctor_reports_shared_guide_still_loads_when_locally_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doctor reports shared_guide_loads when locally disabled on project repo."""
    repo = _init_repo_with_baseline(tmp_path)
    RepoEnablement.for_repo(repo, scope="project").enable()
    RepoEnablement.for_repo(repo, scope="local").disable()

    monkeypatch.chdir(repo)
    results = GuideCheck().run()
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
    RepoEnablement.for_repo(nested, scope="local").enable()
    monkeypatch.chdir(nested)
    assert ConfigStore(outer_cfg).read().notify == "y"
