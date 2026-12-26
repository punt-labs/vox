"""Tests for PersonalTargetGuard: what vox may write or remove in a repository."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from _git_sandbox import (
    break_head,
    commit_all,
    git,
    git_failure,
    init_repo,
    repo_with_bad_head,
    repo_with_corrupt_index,
    stale_gitfile,
)
from _vox_repos import (
    init_repo_with_baseline,
    parent_with_submodule_at,
    repo_with_tracked_local_state,
)

from punt_vox.core import gitignore_entry
from punt_vox.core.atomic_file import AtomicFile
from punt_vox.core.gitignore_entry import VoxGitignore
from punt_vox.core.ignore_text import with_ignore_rules
from punt_vox.core.personal_target_guard import PersonalTargetGuard
from punt_vox.core.regular_text_file import RegularTextFile
from punt_vox.core.rooted_git import GitError, RootedGit
from punt_vox.core.sibling_lock import SiblingLock

_git = git
_init_repo_with_baseline = init_repo_with_baseline
_repo_with_tracked_local_state = repo_with_tracked_local_state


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

        def plant_then_merge(text: str, rules: tuple[str, ...]) -> str:
            exclude.unlink()
            exclude.symlink_to(outside)
            return with_ignore_rules(text, rules)

        with (
            patch.object(gitignore_entry, "with_ignore_rules", plant_then_merge),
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

        def plant_then_open(path: Path, repo: Path) -> VoxGitignore:
            path.parent.mkdir(exist_ok=True)
            path.unlink(missing_ok=True)
            path.symlink_to(outside)
            return for_exclude(path, repo)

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


@pytest.mark.subprocess
class TestAnIgnoredTargetWithAnUncoveredLock:
    """The repo ignores the target but not the lock vox writes beside it."""

    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        repo = init_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text("CLAUDE.local.md\n", encoding="utf-8")
        return repo

    @pytest.fixture
    def linked_exclude(self, repo: Path, tmp_path: Path) -> Path:
        """Make ``info/exclude`` a symlink, which vox refuses to write through."""
        elsewhere = tmp_path / "shared-excludes"
        elsewhere.write_text("*.log\n", encoding="utf-8")
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir()
        exclude.symlink_to(elsewhere)
        return elsewhere

    @staticmethod
    def _verify_and_cover(repo: Path) -> None:
        """Verify ``CLAUDE.local.md`` and cover the lock its writer takes."""
        guard = PersonalTargetGuard(repo)
        guard.verify(repo / "CLAUDE.local.md")
        guard.cover_locks(repo / ".CLAUDE.local.md.punt-import.lock")

    def test_the_lock_rule_alone_is_added(self, repo: Path) -> None:
        self._verify_and_cover(repo)
        lock = ".CLAUDE.local.md.punt-import.lock"
        assert git(repo, "check-ignore", lock).strip() == lock
        exclude = repo / ".git" / "info" / "exclude"
        assert exclude.read_text(encoding="utf-8") == ".*.punt-import.lock\n"

    def test_a_failed_lock_rule_write_is_logged_and_the_target_is_safe(
        self,
        repo: Path,
        linked_exclude: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The target is safe on its own; only the lock is left uncovered."""
        with caplog.at_level(
            logging.WARNING, logger="punt_vox.core.personal_target_guard"
        ):
            self._verify_and_cover(repo)

        assert ".CLAUDE.local.md.punt-import.lock" in caplog.text
        assert "is a symlink" in caplog.text
        assert linked_exclude.read_text(encoding="utf-8") == "*.log\n"

    def test_a_rule_that_re_includes_the_lock_is_named_and_the_target_is_safe(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The exclude rule lands, but ``.gitignore`` outranks it."""
        repo = init_repo(tmp_path / "negated")
        (repo / ".gitignore").write_text("!.*.punt-import.lock\n", encoding="utf-8")

        with caplog.at_level(
            logging.WARNING, logger="punt_vox.core.personal_target_guard"
        ):
            self._verify_and_cover(repo)

        assert ".CLAUDE.local.md.punt-import.lock is not gitignored" in caplog.text
        assert ".gitignore:1:!.*.punt-import.lock" in caplog.text

    def test_a_target_that_is_not_ignored_is_still_refused(
        self, repo: Path, linked_exclude: Path
    ) -> None:
        target = repo / ".claude" / "settings.local.json"
        with pytest.raises(ValueError, match="is a symlink"):
            PersonalTargetGuard(repo).verify(target)
        assert linked_exclude.read_text(encoding="utf-8") == "*.log\n"


@pytest.mark.subprocess
class TestGitCannotAnswer:
    """A git failure is never read as "untracked" or "not ignored"."""

    @pytest.fixture
    def parent_with_submodule(self, tmp_path: Path) -> Path:
        return parent_with_submodule_at(tmp_path)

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
def test_the_index_is_listed_once_for_every_question_a_guard_answers(
    tmp_path: Path,
) -> None:
    repo = _repo_with_tracked_local_state(tmp_path / "repo")
    vox = repo / ".punt-labs" / "local" / "vox"
    guard = PersonalTargetGuard(repo)
    listings: list[tuple[str, ...]] = []
    real_run = RootedGit._run

    def counting(self: RootedGit, args: tuple[str, ...]) -> object:
        if "ls-files" in args:
            listings.append(args)
        return real_run(self, args)

    with patch.object(RootedGit, "_run", counting):
        assert guard.is_tracked(vox / "notes.md")
        assert not guard.is_tracked(vox / "enabled")
        assert not guard.is_tracked(vox / "other.md")
        with pytest.raises(ValueError, match="contains git-tracked file"):
            guard.verify_dir_untracked(vox)

    assert len(listings) == 1


@pytest.mark.subprocess
@pytest.mark.parametrize("ignorecase", [False, True])
def test_an_index_name_that_is_not_utf8_does_not_stop_the_guard(
    tmp_path: Path, ignorecase: bool
) -> None:
    """A tracked name vox never touches cannot fail a question about vox's own."""
    repo = _repo_with_tracked_local_state(tmp_path / "repo")
    git(repo, "config", "core.ignorecase", str(ignorecase).lower())
    blob = git(repo, "hash-object", "-w", "--stdin")
    # Python passes a lone surrogate to git as the raw byte it escapes.
    foreign = os.fsdecode(b"other/\xff.md")
    git(
        repo, "update-index", "--add", "--cacheinfo", f"100644,{blob.strip()},{foreign}"
    )
    vox = repo / ".punt-labs" / "local" / "vox"
    guard = PersonalTargetGuard(repo)

    assert guard.is_tracked(vox / "notes.md")
    assert not guard.is_tracked(vox / "enabled")
    with pytest.raises(ValueError, match="contains git-tracked file"):
        guard.verify_dir_untracked(vox)


@pytest.mark.subprocess
def test_verify_refuses_a_tracked_name_holding_a_carriage_return(
    tmp_path: Path,
) -> None:
    repo = init_repo(tmp_path / "repo")
    tracked = repo / "a\rb"
    try:
        tracked.write_text("keep me\n", encoding="utf-8")
    except OSError as exc:
        pytest.skip(f"this filesystem rejects a carriage return in a name: {exc}")
    commit_all(repo)
    git(repo, "config", "core.excludesFile", "/dev/null")
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("a*\n", encoding="utf-8")

    with pytest.raises(ValueError, match="is tracked in git"):
        PersonalTargetGuard(repo).verify(tracked)
    assert tracked.read_text(encoding="utf-8") == "keep me\n"


@pytest.mark.subprocess
def test_a_refusal_names_the_spelling_the_index_tracks(tmp_path: Path) -> None:
    """The named path is one ``git ls-files`` prints."""
    repo = init_repo(tmp_path / "repo")
    blob = git(repo, "hash-object", "-w", "--stdin").strip()
    tracked = ".punt-labs/local/VOX/enabled"
    git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{tracked}")
    vox = repo / ".punt-labs" / "local" / "vox"
    vox.mkdir(parents=True)
    (vox / "enabled").write_text("", encoding="utf-8")
    guard = PersonalTargetGuard(repo)

    with pytest.raises(ValueError, match=f"is tracked in git as '{tracked}'"):
        guard.verify(vox / "enabled")
    with pytest.raises(ValueError, match=f"contains git-tracked file '{tracked}'"):
        guard.verify_dir_untracked(vox)
    assert git(repo, "ls-files", "--", tracked).strip() == tracked


@pytest.mark.subprocess
class TestARefusalLeavesInfoExcludeAlone:
    """A verify that refuses any target has changed no ignore rule."""

    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        """Return a repo whose ``.gitignore`` re-includes the settings file."""
        repo = init_repo(tmp_path / "repo")
        (repo / ".gitignore").write_text(
            "!.claude/settings.local.json\n", encoding="utf-8"
        )
        return repo

    @pytest.mark.parametrize("existing", [None, "*.log\n"], ids=["absent", "present"])
    def test_a_later_target_no_rule_can_hide(
        self, repo: Path, existing: str | None
    ) -> None:
        exclude = repo / ".git" / "info" / "exclude"
        if existing is not None:
            exclude.parent.mkdir()
            exclude.write_text(existing, encoding="utf-8")

        with pytest.raises(ValueError, match="is not gitignored"):
            PersonalTargetGuard(repo).verify(
                repo / "CLAUDE.local.md", repo / ".claude" / "settings.local.json"
            )

        written = exclude.read_text(encoding="utf-8") if exclude.exists() else None
        assert written == existing

    def test_a_later_tracked_target(self, tmp_path: Path) -> None:
        repo = init_repo(tmp_path / "tracked")
        (repo / "CLAUDE.local.md").write_text("shared\n", encoding="utf-8")
        commit_all(repo)

        with pytest.raises(ValueError, match="is tracked in git"):
            PersonalTargetGuard(repo).verify(
                repo / ".claude" / "settings.local.json", repo / "CLAUDE.local.md"
            )

        assert not (repo / ".git" / "info" / "exclude").exists()

    def test_rules_another_writer_added_since_are_kept(self, repo: Path) -> None:
        exclude = repo / ".git" / "info" / "exclude"
        writer = VoxGitignore.for_exclude(exclude, repo)
        assert writer.ensure() is True
        exclude.write_text(
            exclude.read_text(encoding="utf-8") + "theirs\n", encoding="utf-8"
        )

        writer.withdraw()

        assert exclude.read_text(encoding="utf-8").endswith("theirs\n")


@pytest.mark.subprocess
@pytest.mark.parametrize("existing", [None, "*.log\n"], ids=["absent", "present"])
def test_git_failing_after_the_rules_are_added_leaves_info_exclude_alone(
    tmp_path: Path, existing: str | None
) -> None:
    """Git that cannot answer the recheck refuses with the rules taken back."""
    repo = init_repo(tmp_path / "repo")
    exclude = repo / ".git" / "info" / "exclude"
    if existing is not None:
        exclude.parent.mkdir()
        exclude.write_text(existing, encoding="utf-8")
    says = RootedGit.says

    def fails_once_ruled(git: RootedGit, *args: str) -> bool:
        if exclude.exists() and "CLAUDE.local.md" in exclude.read_text("utf-8"):
            msg = "git timed out"
            raise GitError(msg)
        return says(git, *args)

    with (
        patch.object(RootedGit, "says", fails_once_ruled),
        pytest.raises(GitError, match="git timed out"),
    ):
        PersonalTargetGuard(repo).verify(repo / "CLAUDE.local.md")

    written = exclude.read_text(encoding="utf-8") if exclude.exists() else None
    assert written == existing


@pytest.mark.subprocess
def test_a_link_to_an_ignored_file_spelled_in_another_case_is_accepted(
    tmp_path: Path,
) -> None:
    """The target is in the repository however a case-folding disk spells it."""
    (tmp_path / "Probe").mkdir()
    if not (tmp_path / "pROBE").exists():
        pytest.skip("this disk keeps case, so REPO is another directory than repo")
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo_with_baseline(repo)
    (repo / "docs").mkdir()
    (repo / "docs" / "AGENTS.md").write_text("x\n", encoding="utf-8")
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("/docs/AGENTS.md\n", encoding="utf-8")
    host = repo / "CLAUDE.local.md"
    host.symlink_to(tmp_path / "REPO" / "docs" / "AGENTS.md")

    PersonalTargetGuard(repo).verify(host)


@pytest.mark.subprocess
@pytest.mark.skipif(not Path("/proc/self/cwd").exists(), reason="needs /proc")
def test_a_link_resolving_to_another_spelling_of_the_repo_is_accepted_here_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a case-folding disk does, made runnable: the repo under another name."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo_with_baseline(repo)
    (repo / "docs").mkdir()
    (repo / "docs" / "AGENTS.md").write_text("x\n", encoding="utf-8")
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("/docs/AGENTS.md\n", encoding="utf-8")
    host = repo / "CLAUDE.local.md"
    host.symlink_to("docs/AGENTS.md")
    monkeypatch.chdir(repo)
    alias = Path("/proc/self/cwd") / "docs" / "AGENTS.md"
    real_resolve = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        return alias if self == host else real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)

    PersonalTargetGuard(repo).verify(host)


@pytest.mark.subprocess
def test_refuse_unfixable_accepts_an_untracked_path_it_would_cover(
    tmp_path: Path,
) -> None:
    _git(tmp_path, "init", "--quiet")
    target = tmp_path / "CLAUDE.local.md"
    PersonalTargetGuard(tmp_path).refuse_unfixable(target)
    assert (
        not (tmp_path / ".git" / "info" / "exclude")
        .read_text(encoding="utf-8")
        .count("CLAUDE.local.md")
    )


@pytest.mark.subprocess
def test_refuse_unfixable_refuses_a_gitignore_negation(tmp_path: Path) -> None:
    _git(tmp_path, "init", "--quiet")
    (tmp_path / ".gitignore").write_text("!CLAUDE.local.md\n", encoding="utf-8")
    with pytest.raises(ValueError, match="outranks info/exclude"):
        PersonalTargetGuard(tmp_path).refuse_unfixable(tmp_path / "CLAUDE.local.md")


@pytest.mark.subprocess
def test_refuse_unfixable_refuses_a_tracked_path(tmp_path: Path) -> None:
    _git(tmp_path, "init", "--quiet")
    tracked = tmp_path / "CLAUDE.local.md"
    tracked.write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", "-f", "CLAUDE.local.md")
    with pytest.raises(ValueError, match="is tracked in git"):
        PersonalTargetGuard(tmp_path).refuse_unfixable(tracked)
