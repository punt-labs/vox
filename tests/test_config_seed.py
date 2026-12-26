"""Tests for punt_vox.core.config_target -- seeding a nested repo's own config."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from _git_sandbox import break_head, git, git_failure, init_repo, stale_gitfile

from punt_vox.core.config_target import InheritedConfig
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.sibling_lock import SiblingLock

_VOICE = '---\nvoice: "roger"\n---\n'


@pytest.fixture
def inherited(tmp_path: Path) -> Path:
    """The workspace config directory a nested repo inherits."""
    source = tmp_path / "workspace" / ".punt-labs" / "vox"
    source.mkdir(parents=True)
    (source / "vox.md").write_text(_VOICE)
    (source / "vox.local.md").write_text('---\nvibe: "calm"\n---\n')
    return source


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A nested git repo with no vox config of its own."""
    return init_repo(tmp_path / "workspace" / "inner")


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    """An ignored directory of a real enclosing repository."""
    outer = init_repo(tmp_path / "outer")
    (outer / ".gitignore").write_text("scratch/\n")
    ignored = outer / "scratch"
    ignored.mkdir()
    return ignored


def _own(repo: Path) -> Path:
    return repo / ".punt-labs" / "vox"


class TestSeed:
    def test_ignores_local_state_before_copying(
        self, inherited: Path, repo: Path
    ) -> None:
        """The ignore rule exists by the time the copied vox.local.md does."""
        seen: list[bool] = []
        move_into = InheritedConfig._move_into

        def _move_into(staging: Path, own: Path) -> None:
            rules = (repo / ".gitignore").read_text()
            seen.append(".punt-labs/**/*.local.*" in rules)
            move_into(staging, own)

        with patch.object(InheritedConfig, "_move_into", staticmethod(_move_into)):
            InheritedConfig(inherited).seed(repo, _own(repo))
        assert seen == [True]

    def test_copies_every_inherited_file(self, inherited: Path, repo: Path) -> None:
        InheritedConfig(inherited).seed(repo, _own(repo))
        for name in ("vox.md", "vox.local.md"):
            assert (_own(repo) / name).read_text() == (inherited / name).read_text()
        assert not list(_own(repo).parent.glob(".vox-seed-*"))

    def test_gitignores_the_copied_local_state(
        self, inherited: Path, repo: Path
    ) -> None:
        (repo / ".gitignore").write_text("build/\n")
        InheritedConfig(inherited).seed(repo, _own(repo))
        rules = (repo / ".gitignore").read_text().splitlines()
        assert rules[0] == "build/"
        assert ".punt-labs/**/*.local.*" in rules

    def test_symlinked_gitignore_is_left_alone_with_a_warning(
        self,
        inherited: Path,
        repo: Path,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        target = tmp_path / "elsewhere"
        target.write_text("x\n")
        (repo / ".gitignore").symlink_to(target)
        InheritedConfig(inherited).seed(repo, _own(repo))
        assert target.read_text() == "x\n"
        assert "vox.local.md left trackable" in caplog.text
        assert (_own(repo) / "vox.md").read_text() == _VOICE

    def test_links_into_an_existing_dir_without_config(
        self, inherited: Path, repo: Path
    ) -> None:
        marker = _own(repo) / "enabled"
        marker.parent.mkdir(parents=True)
        marker.touch()
        InheritedConfig(inherited).seed(repo, _own(repo))
        assert (_own(repo) / "vox.md").read_text() == _VOICE
        assert marker.exists()
        assert not list(_own(repo).parent.glob(".vox-seed-*"))

    def test_never_replaces_a_concurrent_writers_file(
        self, inherited: Path, repo: Path
    ) -> None:
        _own(repo).mkdir(parents=True)
        (_own(repo) / "vox.md").write_text("---\nnotify: c\n---\n")
        InheritedConfig(inherited).seed(repo, _own(repo))
        assert (_own(repo) / "vox.md").read_text() == "---\nnotify: c\n---\n"
        assert (_own(repo) / "vox.local.md").exists()

    def test_keeps_the_inherited_file_mode(self, inherited: Path, repo: Path) -> None:
        (inherited / "vox.md").chmod(0o600)
        InheritedConfig(inherited).seed(repo, _own(repo))
        assert (_own(repo) / "vox.md").stat().st_mode & 0o777 == 0o600

    def test_failed_copy_leaves_nothing_behind(
        self, inherited: Path, repo: Path
    ) -> None:
        real_copy = shutil.copy2
        calls: list[Path] = []

        def copy_then_fail(src: Path, dst: Path) -> object:
            calls.append(src)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real_copy(src, dst)

        with (
            patch("punt_vox.core.config_target.shutil.copy2", copy_then_fail),
            pytest.raises(OSError, match="No space"),
        ):
            InheritedConfig(inherited).seed(repo, _own(repo))
        assert not _own(repo).exists()
        assert not list(_own(repo).parent.glob(".vox-seed-*"))


@pytest.mark.subprocess
class TestSeedInsideAnotherRepository:
    """Only the seeded repo's own rules decide whether its state is ignored.

    A repo checked out under another repo's ignored directory (a worktree
    in a scratch directory, say) is ignored by its host, which says nothing
    about what the repo itself would commit.
    """

    def test_real_nested_repo_gets_its_own_ignore_rule(self, scratch: Path) -> None:
        inner = init_repo(scratch / "inner")
        InheritedConfig(None).seed(inner, _own(inner))
        rules = (inner / ".gitignore").read_text().splitlines()
        assert ".punt-labs/**/*.local.*" in rules

    def test_enclosing_repo_does_not_answer_for_a_root_git_rejects(
        self, scratch: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The outer repo ignores ``scratch/``; that says nothing about *inner*.

        Had the outer repo answered, the state would count as ignored and
        nothing would be logged.  Git cannot read *inner*, so no rule is
        written either: the failure is reported instead.
        """
        inner = scratch / "inner"
        (inner / ".git").mkdir(parents=True)
        with caplog.at_level(logging.WARNING):
            InheritedConfig(None).seed(inner, _own(inner))
        assert "vox.local.md left trackable" in caplog.text
        assert git_failure(inner, "check-ignore").search(caplog.text)
        assert not (inner / ".gitignore").exists()


@pytest.mark.subprocess
class TestSeedWhenIgnoringCannotBeAssured:
    """Seeding goes on, writes no rule it cannot justify, and says why."""

    @pytest.fixture
    def outer(self, tmp_path: Path) -> Path:
        return init_repo(tmp_path / "outer")

    @staticmethod
    def _seed(inherited: Path, checkout: Path) -> None:
        InheritedConfig(inherited).seed(checkout, _own(checkout))

    def test_a_repo_git_cannot_read_gets_no_ignore_rule(
        self, inherited: Path, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        break_head(repo)
        with caplog.at_level(logging.WARNING):
            self._seed(inherited, repo)
        assert not (repo / ".gitignore").exists()
        assert "vox.local.md left trackable" in caplog.text
        assert git_failure(repo, "check-ignore").search(caplog.text)
        assert (_own(repo) / "vox.md").read_text() == _VOICE

    def test_a_stale_worktree_inside_a_healthy_repo_gets_no_ignore_rule(
        self, inherited: Path, outer: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        stale = stale_gitfile(outer / "stale")
        with caplog.at_level(logging.WARNING):
            self._seed(inherited, stale)
        assert not (stale / ".gitignore").exists()
        assert not (outer / ".gitignore").exists()
        assert not (outer / ".git" / "info" / "exclude").exists()
        assert git_failure(stale, "check-ignore").search(caplog.text)

    def test_a_gitignore_that_is_not_utf8_is_named_and_left_alone(
        self, inherited: Path, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        (repo / ".gitignore").write_bytes(b"caf\xe9/\n")
        with caplog.at_level(logging.WARNING):
            self._seed(inherited, repo)
        assert (repo / ".gitignore").read_bytes() == b"caf\xe9/\n"
        assert "vox.local.md left trackable" in caplog.text
        assert str(repo / ".gitignore") in caplog.text
        assert "not valid UTF-8" in caplog.text

    def test_a_symlinked_gitignore_is_named(
        self,
        inherited: Path,
        repo: Path,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        target = tmp_path / "elsewhere"
        target.write_text("x\n")
        (repo / ".gitignore").symlink_to(target)
        with caplog.at_level(logging.WARNING):
            self._seed(inherited, repo)
        assert str(repo / ".gitignore") in caplog.text
        assert "symlink" in caplog.text

    def test_a_rule_that_re_includes_the_file_is_reported(
        self, inherited: Path, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A deeper ``.gitignore`` outranks the rules seeding adds above it."""
        deeper = repo / ".punt-labs" / ".gitignore"
        deeper.parent.mkdir()
        deeper.write_text("!vox.local.md\n")
        with caplog.at_level(logging.WARNING):
            self._seed(inherited, repo)
        assert ".punt-labs/**/*.local.*" in (repo / ".gitignore").read_text()
        assert "vox.local.md left trackable" in caplog.text
        assert "still not ignored" in caplog.text
        assert str(_own(repo) / "vox.local.md") in caplog.text

    def test_nothing_is_logged_when_the_rules_take_effect(
        self, inherited: Path, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            self._seed(inherited, repo)
        assert ".punt-labs/**/*.local.*" in (repo / ".gitignore").read_text()
        assert not caplog.records


@pytest.mark.subprocess
class TestSeedBelowTheCheckoutTop:
    """A config under ``<checkout>/packages/app`` is judged by the checkout."""

    @pytest.fixture
    def checkout(self, tmp_path: Path) -> Path:
        return init_repo(tmp_path / "checkout")

    def test_rule_at_the_top_already_covers_it(self, checkout: Path) -> None:
        (checkout / ".gitignore").write_text("*.local.*\n")
        app = checkout / "packages" / "app"
        InheritedConfig(None).seed(checkout, _own(app))
        assert not (app / ".gitignore").exists()
        assert (checkout / ".gitignore").read_text() == "*.local.*\n"

    def test_missing_rule_lands_beside_the_config(self, checkout: Path) -> None:
        app = checkout / "packages" / "app"
        app.mkdir(parents=True)
        InheritedConfig(None).seed(checkout, _own(app))
        assert ".punt-labs/**/*.local.*" in (app / ".gitignore").read_text()
        assert not (checkout / ".gitignore").exists()


class TestSeedSignals:
    """What a caller learns when the ignore rule cannot be assured."""

    def test_the_reason_reaches_a_caller_that_is_collecting(
        self, inherited: Path, repo: Path
    ) -> None:
        break_head(repo)
        with SeedNotices.collected() as notices:
            InheritedConfig(inherited).seed(repo, _own(repo))
        (notice,) = notices
        assert notice.startswith("vox.local.md left trackable: ")
        assert git_failure(repo, "check-ignore").search(notice)
        assert (_own(repo) / "vox.local.md").exists()

    def test_nothing_is_reported_when_the_rules_take_effect(
        self, inherited: Path, repo: Path
    ) -> None:
        with SeedNotices.collected() as notices:
            InheritedConfig(inherited).seed(repo, _own(repo))
        assert notices == []

    def test_a_peer_holding_the_gitignore_lock_aborts_the_seed(
        self, inherited: Path, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Lock contention is not skipped past: the caller is told to retry."""
        monkeypatch.setattr(SiblingLock, "_ACQUIRE_ATTEMPTS", 1)
        monkeypatch.setattr(SiblingLock, "_ACQUIRE_INTERVAL_S", 0)
        host = repo / ".gitignore"
        peer = SiblingLock(
            host, lock_path=repo / ".punt-labs" / "local" / "vox" / "gitignore.lock"
        )
        with peer.held(), pytest.raises(TimeoutError, match="retry"):
            InheritedConfig(inherited).seed(repo, _own(repo))
        assert not _own(repo).exists()
        assert not host.exists()


class TestStateTrackedUnderAnotherSpelling:
    """A tracked ``VOX.local.md`` may be the file vox would write, or another one."""

    _TRACKED = ".punt-labs/vox/VOX.local.md"

    def test_the_refusal_stops_the_seed_and_names_the_tracked_spelling(
        self, inherited: Path, repo: Path
    ) -> None:
        blob = git(repo, "hash-object", "-w", "--stdin").strip()
        git(
            repo,
            "update-index",
            "--add",
            "--cacheinfo",
            f"100644,{blob},{self._TRACKED}",
        )
        with pytest.raises(ValueError, match=f"tracked in git as '{self._TRACKED}'"):
            InheritedConfig(inherited).seed(repo, _own(repo))
        assert not (_own(repo) / "vox.local.md").exists()
        assert not (repo / ".gitignore").exists()
