"""Tests for punt_vox.dirs -- cross-platform path resolution."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from _git_sandbox import break_head, commit_all, git, init_repo

from punt_vox.config import ConfigStore
from punt_vox.dirs import (
    DEFAULT_CONFIG_DIR,
    _read_xdg_music_dir,  # pyright: ignore[reportPrivateUsage]
    _resolve_music_dir,  # pyright: ignore[reportPrivateUsage]
    default_output_dir,
    find_config_dir,
    find_repo_root,
    resolve_config_dir,
    writable_config_dir,
)
from punt_vox.nudge_hook import NudgeHook
from punt_vox.rooted_git import RootedGit
from punt_vox.seed_notices import SeedNotices

# ---------------------------------------------------------------------------
# DEFAULT_CONFIG_DIR
# ---------------------------------------------------------------------------


class TestDefaultConfigDir:
    def test_uses_punt_labs_subdir(self) -> None:
        assert Path(".punt-labs/vox") == DEFAULT_CONFIG_DIR


# ---------------------------------------------------------------------------
# find_repo_root
# ---------------------------------------------------------------------------


class TestFindRepoRoot:
    def test_finds_git_directory(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        assert find_repo_root(tmp_path) == tmp_path

    def test_returns_none_when_no_git(self, tmp_path: Path) -> None:
        isolated = tmp_path / "no-git"
        isolated.mkdir()
        # Walk is bounded by tmp_path; real .git above tmp_path may
        # exist, so patch Path.parents to ensure isolation.
        with patch("punt_vox.dirs.Path.cwd", return_value=isolated):
            result = find_repo_root(isolated)
        # The result may find a real .git above tmp_path on the test
        # host, so only assert None when isolated dir is truly rootless.
        if result is not None:
            assert not result.is_relative_to(isolated)

    def test_walks_up_from_subdirectory(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        subdir = tmp_path / "src" / "pkg"
        subdir.mkdir(parents=True)
        assert find_repo_root(subdir) == tmp_path

    def test_submodule_git_file(self, tmp_path: Path) -> None:
        """Submodules use a .git file (not directory) pointing to the parent."""
        (tmp_path / ".git").write_text("gitdir: ../.git/modules/sub\n")
        assert find_repo_root(tmp_path) == tmp_path


# ---------------------------------------------------------------------------
# find_config_dir
# ---------------------------------------------------------------------------


class TestFindConfigDir:
    def test_finds_dir_with_vox_md(self, tmp_path: Path) -> None:
        config_dir = tmp_path / ".punt-labs" / "vox"
        config_dir.mkdir(parents=True)
        (config_dir / "vox.md").write_text("---\nnotify: y\n---\n")
        result = find_config_dir(tmp_path)
        assert result == config_dir

    def test_finds_dir_with_vox_local_md(self, tmp_path: Path) -> None:
        config_dir = tmp_path / ".punt-labs" / "vox"
        config_dir.mkdir(parents=True)
        (config_dir / "vox.local.md").write_text("---\nvibe: calm\n---\n")
        result = find_config_dir(tmp_path)
        assert result == config_dir

    def test_no_legacy_fallback(self, tmp_path: Path) -> None:
        legacy = tmp_path / ".vox" / "config.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("---\nnotify: y\n---\n")
        result = find_config_dir(tmp_path)
        if result is not None:
            assert not result.is_relative_to(tmp_path / ".vox")

    def test_returns_none_when_absent(self, tmp_path: Path) -> None:
        isolated = tmp_path / "isolated"
        isolated.mkdir()
        with patch("punt_vox.dirs.Path.cwd", return_value=isolated):
            result = find_config_dir(isolated)
        if result is not None:
            assert not result.is_relative_to(isolated)

    def test_walks_up_to_parent(self, tmp_path: Path) -> None:
        config_dir = tmp_path / ".punt-labs" / "vox"
        config_dir.mkdir(parents=True)
        (config_dir / "vox.md").write_text("---\n---\n")
        child = tmp_path / "sub" / "dir"
        child.mkdir(parents=True)
        result = find_config_dir(child)
        assert result == config_dir

    def test_subdir_resolves_repo_not_above(self, tmp_path: Path) -> None:
        # start = repo/src/pkg resolves the repo's own config (walk-up
        # bounded to the first ancestor with config).
        repo = tmp_path / "vox"
        config_dir = repo / ".punt-labs" / "vox"
        config_dir.mkdir(parents=True)
        (config_dir / "vox.md").write_text("---\n---\n")
        subdir = repo / "src" / "punt_vox"
        subdir.mkdir(parents=True)
        result = find_config_dir(subdir)
        assert result == config_dir

    def test_child_config_wins_over_parent(self, tmp_path: Path) -> None:
        # Nested layout: parent and child both have config. start=child
        # resolves the child's config, never climbing past the first match.
        parent_config = tmp_path / ".punt-labs" / "vox"
        parent_config.mkdir(parents=True)
        (parent_config / "vox.md").write_text("---\n---\n")
        child = tmp_path / "vox"
        child_config = child / ".punt-labs" / "vox"
        child_config.mkdir(parents=True)
        (child_config / "vox.md").write_text("---\n---\n")
        result = find_config_dir(child)
        assert result == child_config

    def test_legacy_config_md_resolves_none(self, no_config_dir: Path) -> None:
        # A dir with only legacy config.md (no vox.md/vox.local.md) resolves None.
        # no_config_dir has no ambient .punt-labs/vox above it, so the walk
        # cannot leak into the real repo config (fails under TMPDIR=.tmp).
        legacy_dir = no_config_dir / ".punt-labs" / "vox"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "config.md").write_text("---\nnotify: y\n---\n")
        isolated = no_config_dir / "leaf"
        isolated.mkdir()
        result = find_config_dir(isolated)
        assert result is None


class TestResolveConfigDir:
    @pytest.fixture(autouse=True)
    def _real_find_config_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)

    def test_prefers_the_nearest_repo_config(self, tmp_path: Path) -> None:
        config = tmp_path / ".punt-labs" / "vox"
        config.mkdir(parents=True)
        (config / "vox.md").write_text("---\nprovider: polly\n---\n")
        child = tmp_path / "a"
        child.mkdir()

        assert resolve_config_dir(child) == config.resolve()

    def test_a_dangling_config_symlink_is_named_in_a_warning(
        self,
        outside_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        home = outside_repo / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        repo = outside_repo / "repo"
        config = repo / ".punt-labs" / "vox"
        config.mkdir(parents=True)
        link = config / "vox.md"
        link.symlink_to(outside_repo / "gone.md")

        with caplog.at_level(logging.WARNING, logger="punt_vox.dirs"):
            chosen = resolve_config_dir(repo)

        assert chosen == ConfigStore.global_dir()
        assert str(link) in caplog.text

    def test_a_dangling_link_warns_once_per_path_not_on_every_read(
        self,
        outside_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        home = outside_repo / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        repo = outside_repo / "repo2"
        config = repo / ".punt-labs" / "vox"
        config.mkdir(parents=True)
        link = config / "vox.md"
        link.symlink_to(outside_repo / "gone2.md")

        with caplog.at_level(logging.WARNING, logger="punt_vox.dirs"):
            for _ in range(3):
                resolve_config_dir(repo)

        assert caplog.text.count(str(link)) == 1

    def test_an_unreadable_ancestor_does_not_stop_a_nearer_config_winning(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = outside_repo / "repo3"
        config = repo / ".punt-labs" / "vox"
        config.mkdir(parents=True)
        (config / "vox.md").write_text("---\nprovider: polly\n---\n")
        child = repo / "src"
        child.mkdir()
        real = Path.is_symlink

        def _denied(self: Path) -> bool:
            if self.parent == outside_repo / ".punt-labs" / "vox":
                raise PermissionError(13, "denied", str(self))
            return real(self)

        monkeypatch.setattr(Path, "is_symlink", _denied)

        assert resolve_config_dir(child) == config.resolve()

    def test_the_fallback_to_global_is_logged_once_at_debug(
        self,
        outside_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setenv("HOME", str(outside_repo / "home"))
        elsewhere = outside_repo / "elsewhere"
        elsewhere.mkdir()

        with caplog.at_level(logging.DEBUG, logger="punt_vox.dirs"):
            resolve_config_dir(elsewhere)

        (record,) = caplog.records
        assert record.levelno == logging.DEBUG
        assert str(ConfigStore.global_dir()) in record.getMessage()

    def test_falls_back_to_the_global_dir_not_a_cwd_relative_one(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = outside_repo / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        elsewhere = outside_repo / "elsewhere"
        elsewhere.mkdir()

        assert resolve_config_dir(elsewhere) == ConfigStore.global_dir()
        assert ConfigStore.global_dir() == home / ".punt-labs" / "vox"


# ---------------------------------------------------------------------------
# writable_config_dir
# ---------------------------------------------------------------------------


def _config(root: Path, **files: str) -> Path:
    """Write ``.punt-labs/vox/<name>`` files under *root*; return the dir."""
    config_dir = root / ".punt-labs" / "vox"
    config_dir.mkdir(parents=True)
    for name, text in files.items():
        (config_dir / name.replace("_", ".")).write_text(text)
    return config_dir


class TestGlobalConfigIsNotARepoConfig:
    """The walk climbs through ``$HOME``; it must not take the global dir."""

    @pytest.fixture(autouse=True)
    def _home_with_global_config(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = outside_repo / "home"
        (home / ".punt-labs" / "vox").mkdir(parents=True)
        (home / ".punt-labs" / "vox" / "vox.local.md").write_text(
            "---\nlog_level: debug\n---\n"
        )
        (home / "scratch").mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.chdir(home / "scratch")
        monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)
        monkeypatch.setattr(
            "punt_vox.dirs.find_repo_root", MagicMock(return_value=None)
        )

    def test_the_walk_does_not_find_the_global_dir(self) -> None:
        assert find_config_dir() is None

    def test_a_write_from_under_home_stays_local(self, outside_repo: Path) -> None:
        local = outside_repo.resolve() / "home" / "scratch" / DEFAULT_CONFIG_DIR

        assert writable_config_dir() == local

    def test_hooks_stay_silent_there(self) -> None:
        """A hook resolves its config as ``find_config_dir(cwd) or enabled_dir``."""
        cwd = Path.cwd()

        assert find_config_dir(cwd) is None
        assert ConfigStore.enabled_dir(cwd) is None

    def test_reads_still_reach_the_global_dir(self) -> None:
        assert resolve_config_dir() == ConfigStore.global_dir()


class TestRepoRootedAtHome:
    """A git repo whose root is ``$HOME`` owns the global dir as its config."""

    @pytest.fixture(autouse=True)
    def _home_is_a_repo(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = outside_repo / "home"
        (home / ".git").mkdir(parents=True)
        _config(home, vox_local_md="---\nnotify: y\n---\n")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.chdir(home)
        monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)

    def test_the_walk_finds_the_repos_own_config(self) -> None:
        assert find_config_dir(Path.cwd()) == ConfigStore.global_dir()

    def test_a_directory_below_the_repo_finds_it_too(self) -> None:
        below = Path.cwd() / "sub"
        below.mkdir()

        assert find_config_dir(below) == ConfigStore.global_dir()


class TestWritableConfigDirIsAbsolute:
    def test_a_later_chdir_does_not_move_the_store(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = outside_repo / "first"
        second = outside_repo / "second"
        first.mkdir()
        second.mkdir()
        monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)
        monkeypatch.setattr(
            "punt_vox.dirs.find_repo_root", MagicMock(return_value=None)
        )
        monkeypatch.chdir(first)

        held = writable_config_dir()
        monkeypatch.chdir(second)

        assert held.is_absolute()
        assert held == first / DEFAULT_CONFIG_DIR
        assert ConfigStore(held).dir == first / DEFAULT_CONFIG_DIR

    def test_it_honors_start_for_the_fallback(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        elsewhere = outside_repo / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)
        monkeypatch.setattr(
            "punt_vox.dirs.find_repo_root", MagicMock(return_value=None)
        )

        assert writable_config_dir(elsewhere) == elsewhere / DEFAULT_CONFIG_DIR


class TestWritableConfigDir:
    @pytest.fixture(autouse=True)
    def _real_find_config_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The hermetic_config fixture pins dirs.find_config_dir; walk for real.
        monkeypatch.setattr("punt_vox.dirs.find_config_dir", find_config_dir)

    def test_inherited_config_seeds_inner_repo(self, tmp_path: Path) -> None:
        outer = _config(
            tmp_path, vox_md='---\nvoice: "roger"\n---\n', vox_local_md="---\n---\n"
        )
        inner = tmp_path / "inner"
        (inner / ".git").mkdir(parents=True)
        assert find_config_dir(inner) == outer

        own = writable_config_dir(inner / "src")

        assert own == inner / ".punt-labs" / "vox"
        assert own is not None
        assert (own / "vox.md").read_text() == '---\nvoice: "roger"\n---\n'
        assert (own / "vox.local.md").read_text() == "---\n---\n"
        assert find_config_dir(inner) == own

    def test_seeds_only_files_the_inherited_config_has(self, tmp_path: Path) -> None:
        _config(tmp_path, vox_md="---\n---\n")
        inner = tmp_path / "inner"
        (inner / ".git").mkdir(parents=True)
        own = writable_config_dir(inner)
        assert own is not None
        assert not (own / "vox.local.md").exists()

    def test_repo_with_own_config_writes_there(self, tmp_path: Path) -> None:
        _config(tmp_path, vox_md="---\n---\n")
        inner = tmp_path / "inner"
        (inner / ".git").mkdir(parents=True)
        own = _config(inner, vox_local_md="---\n---\n")
        assert writable_config_dir(inner) == own
        assert not (own / "vox.md").exists()

    def test_outside_a_repo_writes_the_found_config(self, tmp_path: Path) -> None:
        found = _config(tmp_path, vox_md="---\n---\n")
        child = tmp_path / "child"
        child.mkdir()
        with patch("punt_vox.dirs.find_repo_root", return_value=None):
            assert writable_config_dir(child) == found

    def test_first_write_targets_repo_root_without_seeding(
        self, no_config_dir: Path
    ) -> None:
        (no_config_dir / ".git").mkdir()
        child = no_config_dir / "src"
        child.mkdir()

        assert writable_config_dir(child) == no_config_dir / DEFAULT_CONFIG_DIR
        assert not (no_config_dir / DEFAULT_CONFIG_DIR).exists()

    @pytest.mark.subprocess
    def test_first_write_ignores_local_state(self, no_config_dir: Path) -> None:
        repo = no_config_dir
        child = repo / "a" / "b"
        child.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        host_ignore = "build/\n"
        gitignore = repo / ".gitignore"
        gitignore.write_text(host_ignore, encoding="utf-8")

        store = ConfigStore(writable_config_dir(child))
        store.write_field("vibe", "focused")
        store.write_field("voice", "roger")

        status = subprocess.check_output(
            ["git", "-c", "core.excludesFile=", "status", "--short", "-uall"],
            cwd=repo,
            text=True,
        ).splitlines()
        assert (repo / DEFAULT_CONFIG_DIR / "vox.local.md").is_file()
        assert not (repo / DEFAULT_CONFIG_DIR / "vox.md").exists()
        assert status == ["?? .gitignore"]
        assert gitignore.read_text(encoding="utf-8").startswith(host_ignore)

    @pytest.mark.subprocess
    @pytest.mark.parametrize("scope", ["", "pkg"], ids=["root", "nested"])
    def test_first_local_write_ignores_state_with_committed_config(
        self, no_config_dir: Path, scope: str
    ) -> None:
        repo = no_config_dir
        base = repo / scope
        own = _config(base, vox_md='---\nvoice: "roger"\n---\n')
        child = base / "a" / "b"
        child.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--template="], cwd=repo, check=True)
        subprocess.run(
            ["git", "-c", "core.excludesFile=", "add", str(own / "vox.md")],
            cwd=repo,
            check=True,
        )
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
                "commit",
                "-qm",
                "base",
            ],
            cwd=repo,
            check=True,
        )

        ConfigStore(writable_config_dir(child)).write_field("vibe", "focused")

        status = subprocess.check_output(
            ["git", "-c", "core.excludesFile=", "status", "--short", "-uall"],
            cwd=repo,
            text=True,
        ).splitlines()
        assert (own / "vox.local.md").is_file()
        ignore = (base / ".gitignore").relative_to(repo).as_posix()
        assert status == [f"?? {ignore}"]

    @pytest.mark.subprocess
    def test_nested_config_ignored_by_the_top_gitignore_gains_no_gitignore(
        self, no_config_dir: Path
    ) -> None:
        """A config below the repository top is judged by the whole checkout."""
        repo = no_config_dir
        base = repo / "packages" / "app"
        own = _config(base, vox_md='---\nvoice: "roger"\n---\n')
        child = base / "src"
        child.mkdir()
        init_repo(repo)
        (repo / ".gitignore").write_text("*.local.*\n", encoding="utf-8")

        assert writable_config_dir(child) == own

        assert not (base / ".gitignore").exists()
        assert (repo / ".gitignore").read_text(encoding="utf-8") == "*.local.*\n"

    @pytest.mark.subprocess
    def test_the_ignore_rule_is_added_once_git_can_be_asked_again(
        self, no_config_dir: Path
    ) -> None:
        """A write that could not assure the rule does not close the question."""
        repo = break_head(init_repo(no_config_dir))
        own = _config(repo, vox_md='---\nvoice: "roger"\n---\n')

        with SeedNotices.collected() as first:
            ConfigStore(writable_config_dir(repo)).write_field("vibe", "calm")
        assert (own / "vox.local.md").is_file()
        assert not (repo / ".gitignore").exists()
        assert len(first) == 1

        (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        with SeedNotices.collected() as second:
            ConfigStore(writable_config_dir(repo)).write_field("vibe", "focused")

        assert second == []
        assert ".punt-labs/**/*.local.*" in (repo / ".gitignore").read_text()
        assert "vox.local.md" not in git(repo, "status", "--short", "-uall")

    @pytest.mark.subprocess
    def test_a_repo_that_commits_its_local_state_is_left_alone(
        self, no_config_dir: Path
    ) -> None:
        """No rule is written and no warning raised, write after write."""
        repo = init_repo(no_config_dir)
        own = _config(repo, vox_md='---\nvoice: "roger"\n---\n')
        (own / "vox.local.md").write_text("---\n---\n")
        commit_all(repo)

        for mood in ("calm", "focused"):
            with SeedNotices.collected() as notices:
                ConfigStore(writable_config_dir(repo)).write_field("vibe", mood)
            assert notices == []

        assert not (repo / ".gitignore").exists()
        changed = git(repo, "status", "--short", "-uall").splitlines()
        assert " M .punt-labs/vox/vox.local.md" in changed

    @pytest.mark.subprocess
    def test_local_state_a_hook_created_is_ignored_by_the_next_setting_write(
        self, no_config_dir: Path
    ) -> None:
        """The prompt hook writes its counter without asking git anything.

        It runs on every prompt, so it pays for no git process and adds no
        rule; the next setting write finds the file unignored and adds one.
        """
        repo = init_repo(no_config_dir)
        own = _config(repo, vox_md='---\nvoice: "roger"\n---\n')
        asked: list[tuple[str, ...]] = []
        run = RootedGit._run

        def counting(
            rooted: RootedGit, args: tuple[str, ...]
        ) -> subprocess.CompletedProcess[str]:
            # Record from the subcommand on, without git's own leading options.
            asked.append(tuple(arg for arg in args if arg != "--literal-pathspecs"))
            return run(rooted, args)

        with patch.object(RootedGit, "_run", counting):
            assert NudgeHook(own).persist(1) is True
            assert find_config_dir(repo) == own
            assert asked == []
            assert (own / "vox.local.md").is_file()
            assert not (repo / ".gitignore").exists()

            ConfigStore(writable_config_dir(repo)).write_field("vibe", "calm")
            assert [args[0] for args in asked] == [
                "check-ignore",
                "ls-files",
                "check-ignore",
            ]
            assert ".punt-labs/**/*.local.*" in (repo / ".gitignore").read_text()

            asked.clear()
            ConfigStore(writable_config_dir(repo)).write_field("vibe", "focused")
            assert [args[0] for args in asked] == ["check-ignore"]

        assert "vox.local.md" not in git(repo, "status", "--short", "-uall")

    @pytest.mark.parametrize("entry", ["vox.md", "vox.local.md", "directory", "locks"])
    @pytest.mark.parametrize("inherited", [False, True], ids=["fresh", "inherited"])
    def test_first_write_refuses_a_destination_outside_the_checkout(
        self, no_config_dir: Path, entry: str, *, inherited: bool
    ) -> None:
        if inherited:
            workspace_config = no_config_dir / DEFAULT_CONFIG_DIR
            workspace_config.mkdir(parents=True)
            (workspace_config / "vox.md").write_text("---\nnotify: n\n---\n")
        repo = no_config_dir / "repo"
        child = repo / "src"
        child.mkdir(parents=True)
        (repo / ".git").mkdir()
        config = repo / DEFAULT_CONFIG_DIR
        outside = no_config_dir / "outside"
        if entry in {"directory", "locks"}:
            config.parent.mkdir()
            outside.mkdir()
            link = config if entry == "directory" else config.parent / "local"
            link.symlink_to(outside, target_is_directory=True)
        else:
            config.mkdir(parents=True)
            (config / entry).symlink_to(outside)

        with pytest.raises(OSError, match="outside the Git checkout"):
            writable_config_dir(child)
        assert not (repo / ".gitignore").exists()
        if entry in {"directory", "locks"}:
            assert not list(outside.iterdir())
        else:
            assert not outside.exists()

    def test_no_config_or_repo(self, tmp_path: Path) -> None:
        with (
            patch("punt_vox.dirs.find_config_dir", return_value=None),
            patch("punt_vox.dirs.find_repo_root", return_value=None),
        ):
            assert (
                writable_config_dir(tmp_path) == tmp_path.resolve() / DEFAULT_CONFIG_DIR
            )


# ---------------------------------------------------------------------------
# XDG music directory
# ---------------------------------------------------------------------------


class TestReadXdgMusicDir:
    def test_parses_music_dir(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Musik"\n')
        with patch("punt_vox.dirs.Path.home", return_value=tmp_path):
            result = _read_xdg_music_dir()
        assert result == tmp_path / "Musik"

    def test_returns_none_when_file_missing(self, tmp_path: Path) -> None:
        with patch("punt_vox.dirs.Path.home", return_value=tmp_path):
            result = _read_xdg_music_dir()
        assert result is None

    def test_returns_none_when_key_missing(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_DESKTOP_DIR="$HOME/Desktop"\n')
        with patch("punt_vox.dirs.Path.home", return_value=tmp_path):
            result = _read_xdg_music_dir()
        assert result is None

    def test_expands_home(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Music"\n')
        with patch("punt_vox.dirs.Path.home", return_value=tmp_path):
            result = _read_xdg_music_dir()
        assert result == tmp_path / "Music"


# ---------------------------------------------------------------------------
# _resolve_music_dir
# ---------------------------------------------------------------------------


class TestResolveMusicDir:
    def test_linux_with_xdg(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_text('XDG_MUSIC_DIR="$HOME/Musik"\n')
        with (
            patch("punt_vox.dirs.sys.platform", "linux"),
            patch("punt_vox.dirs.Path.home", return_value=tmp_path),
        ):
            result = _resolve_music_dir()
        assert result == tmp_path / "Musik"

    def test_linux_fallback(self, tmp_path: Path) -> None:
        with (
            patch("punt_vox.dirs.sys.platform", "linux"),
            patch("punt_vox.dirs.Path.home", return_value=tmp_path),
        ):
            result = _resolve_music_dir()
        assert result == tmp_path / "Music"

    def test_linux_fallback_with_non_utf8_xdg_file(self, tmp_path: Path) -> None:
        dirs_file = tmp_path / ".config" / "user-dirs.dirs"
        dirs_file.parent.mkdir(parents=True)
        dirs_file.write_bytes(b'# Invalid UTF-8: \xff\nXDG_MUSIC_DIR="$HOME/Musik"\n')
        with (
            patch("punt_vox.dirs.sys.platform", "linux"),
            patch("punt_vox.dirs.Path.home", return_value=tmp_path),
        ):
            result = _resolve_music_dir()
        assert result == tmp_path / "Music"

    def test_macos(self, tmp_path: Path) -> None:
        with (
            patch("punt_vox.dirs.sys.platform", "darwin"),
            patch("punt_vox.dirs.Path.home", return_value=tmp_path),
        ):
            result = _resolve_music_dir()
        assert result == tmp_path / "Music"

    def test_windows(self, tmp_path: Path) -> None:
        with (
            patch("punt_vox.dirs.sys.platform", "win32"),
            patch("punt_vox.dirs.Path.home", return_value=tmp_path),
        ):
            result = _resolve_music_dir()
        assert result == tmp_path / "Music"


# ---------------------------------------------------------------------------
# default_output_dir
# ---------------------------------------------------------------------------


class TestDefaultOutputDir:
    def test_env_override(self, tmp_path: Path) -> None:
        custom = str(tmp_path / "custom")
        with patch.dict("os.environ", {"VOX_OUTPUT_DIR": custom}):
            result = default_output_dir()
        assert result == Path(custom)

    def test_platform_default(self, tmp_path: Path) -> None:
        with patch("punt_vox.dirs._resolve_music_dir", return_value=tmp_path / "Music"):
            import os

            os.environ.pop("VOX_OUTPUT_DIR", None)
            result = default_output_dir()
        assert result == tmp_path / "Music" / "vox"
