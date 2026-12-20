"""Compare files on disk with what git records, by content, mode and type."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.rooted_git import RootedGit

__all__ = ["DiskFiles"]


@final
class DiskFiles:
    """What a checkout's files are, set against the index or a commit.

    Content, executable bit and file type all count: a file replaced by a
    symlink with the same text is a different file.
    """

    __slots__ = ()

    @staticmethod
    def hides_edits(git: RootedGit, worktree: Path) -> bool:
        """Check for files told to look unchanged whose content is not the index's.

        ``assume-unchanged`` and ``skip-worktree`` keep their edits out of
        status. A skip-worktree file absent from disk (outside a sparse
        checkout's cone) hides nothing.
        """
        for entry in filter(None, git.output("ls-files", "-v", "-z").split("\0")):
            tag = entry[0]
            # Assume-unchanged hides a deletion too; a sparse checkout's
            # skip-worktree file is meant to be absent.
            hidden = tag.islower() or tag == "S"
            if hidden and DiskFiles._differs(
                git, worktree, entry[2:], gone=tag.islower()
            ):
                return True
        return False

    @staticmethod
    def foreign(git: RootedGit, worktree: Path, start: str) -> list[str]:
        """List the files of an unindexed checkout that the launch did not write.

        A file is the launch's only when the commit *start* tracks that name
        with the same content and mode, or when it is empty and untracked. A
        tracked name holding other content is someone's edit.
        """
        tracked = DiskFiles._tracked_blobs(git, start)
        return sorted(
            path.relative_to(worktree).as_posix()
            for path in DiskFiles._files_in(worktree)
            if not DiskFiles._launch_wrote(git, tracked, worktree, path)
        )

    @staticmethod
    def blob(git: RootedGit, found: Path) -> tuple[str, str]:
        """Return the mode and blob id git would record for the file as it is."""
        if found.is_symlink():
            target = str(found.readlink())
            blob = git.output("hash-object", "--stdin", stdin=target).strip()
            return "120000", blob
        executable = found.stat().st_mode & stat.S_IXUSR
        blob = git.output("hash-object", "--no-filters", "--", str(found)).strip()
        return ("100755" if executable else "100644"), blob

    @staticmethod
    def _differs(git: RootedGit, worktree: Path, path: str, *, gone: bool) -> bool:
        """Check whether the file on disk is anything but what the index holds.

        A file missing from disk differs when *gone* says its absence is an
        edit.
        """
        found = worktree / path
        if not found.exists() and not found.is_symlink():
            return gone
        mode, staged = git.output("ls-files", "-s", "-z", "--", path).split()[:2]
        return DiskFiles.blob(git, found) != (mode, staged)

    @staticmethod
    def _tracked_blobs(git: RootedGit, start: str) -> dict[str, tuple[str, str]]:
        """Map each file the commit tracks to its mode and blob id."""
        tracked: dict[str, tuple[str, str]] = {}
        for entry in filter(None, git.output("ls-tree", "-r", "-z", start).split("\0")):
            meta, name = entry.split("\t", 1)
            mode, _kind, blob = meta.split()
            tracked[name] = (mode, blob)
        return tracked

    @staticmethod
    def _files_in(worktree: Path) -> list[Path]:
        """List every file and symlink under the directory, but not git's own."""
        return [
            path
            for path in worktree.rglob("*")
            if (path.is_symlink() or not path.is_dir())
            and path.relative_to(worktree).parts[0] != ".git"
        ]

    @staticmethod
    def _launch_wrote(
        git: RootedGit,
        tracked: dict[str, tuple[str, str]],
        worktree: Path,
        path: Path,
    ) -> bool:
        """Check that the file is exactly what the commit tracks there.

        A name the commit tracks must match its blob and mode, so a truncated
        file is an edit. Only an untracked empty regular file is debris; any
        other kind of file (a pipe, a socket) is someone's.
        """
        name = path.relative_to(worktree).as_posix()
        if not path.is_symlink() and not stat.S_ISREG(path.lstat().st_mode):
            return False
        if name not in tracked:
            return not path.is_symlink() and path.stat().st_size == 0
        return tracked[name] == DiskFiles.blob(git, path)
