"""Decide whether a write to a host file may follow the link the host may be.

A ``CLAUDE.md`` that is a symlink is followed only when its target lies in the
host's own directory or below it (``CLAUDE.md -> AGENTS.md``,
``CLAUDE.md -> docs/AGENTS.md``). Any other link is refused, so a checkout
cannot make vox rewrite a file outside it -- ``CLAUDE.md -> ../victim.txt`` or
``CLAUDE.md -> ~/.bashrc`` -- by linking the host there
(``tool-enable-disable.md`` TED-15).
"""

from __future__ import annotations

import contextlib
import errno
import os
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.folded_name import FoldedName
from punt_vox.host_rule import NO_RULE, HostRule
from punt_vox.path_containment import Containment
from punt_vox.pinned_directory import PinnedDirectory
from punt_vox.sibling_lock import SiblingLock

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["HostLink"]


@final
class HostLink:
    """The file a write to one host path replaces, checked for containment."""

    __slots__ = ("_host", "_lock", "_rule")

    _host: Path
    _lock: SiblingLock
    _rule: HostRule

    # A chain longer than the kernel follows is a loop; strict resolution
    # already refused any real loop before a chain is walked.
    _MAX_HOPS: ClassVar[int] = 40
    # ``O_PATH`` opens a directory for lookups by name without the right to read
    # it; where the system has none, a readable directory is all that opens.
    _SEARCH_ONLY: ClassVar[int] = getattr(os, "O_PATH", os.O_RDONLY)

    def __new__(cls, host: Path, rule: HostRule = NO_RULE) -> Self:
        """Bind the host path as written, never its resolved target.

        *rule* is applied to the target :meth:`pinned_target` decides; the
        default accepts any target the containment test allows.
        """
        self = super().__new__(cls)
        self._host = host
        self._lock = SiblingLock(host)
        self._rule = rule
        return self

    @property
    def host(self) -> Path:
        """Return the host path as written."""
        return self._host

    def write_target(self) -> Path:
        """Return the file a write to the host replaces: it, or the file it links to.

        Only the host itself is checked; a linked parent directory is resolved
        on both sides of the comparison, so it neither escapes nor refuses.

        Raises:
            ValueError: The host is a link whose target leaves its directory,
                a loop, or a dangling chain whose destination cannot be known;
                or the file it names exists and is not a regular file.
        """
        if not self._host.is_symlink():
            return self._regular(self._host)
        target = self._resolved()
        if not Containment(self._host.parent).holds(target):
            msg = (
                f"{self._name} links outside its directory to {str(target)!r}; "
                "refusing to write through it"
            )
            raise ValueError(msg)
        return self._regular(target)

    @property
    def lock_path(self) -> Path:
        """Return the sibling lock every write of the host file takes."""
        return self._lock.path

    @contextlib.contextmanager
    def held(self, *, create: bool) -> Generator[tuple[PinnedDirectory, str]]:
        """Hold the host's lock and yield the target's directory and name.

        The host's directory is opened once and the lock is taken through that
        descriptor. The target is then decided under the lock and reached from
        the same descriptor, so nothing swapped in while the lock was awaited,
        or after the decision, is written through.
        """
        self.write_target()  # a link that already leaves: no lock file
        base = self._host.parent.resolve()
        with (
            PinnedDirectory.opened(base, create=create) as root,
            self._lock.held(dir_fd=root.fd),
            self.pinned_target(root, create=create) as target,
        ):
            yield target

    @contextlib.contextmanager
    def pinned_target(
        self, root: PinnedDirectory, *, create: bool
    ) -> Generator[tuple[PinnedDirectory, str]]:
        """Yield the directory holding the write target, and the target's name.

        *root* is the host's own directory, opened once by the caller, which
        also holds the lock. The target is decided here, from the host as it is
        now, and the rule is applied to it. Its directory is then reached from
        *root* alone, one component at a time and never by resolving the path
        again, and must be the very directory the decision named: a component
        swapped for a link or another directory after the decision is refused,
        never written through.

        Raises:
            ValueError: :meth:`write_target` or the rule refuses the target, or a
                directory on the way to it is a link or is not the one decided.
            FileNotFoundError: A directory on the way is absent and *create* is
                false.
        """
        target = self.write_target()
        # Identity first, then the rule: the directory the rule is applied to is
        # then never one that was swapped in between the check and the capture,
        # for the descent below must arrive at the directory captured here.
        decided = self._identity(target.parent)
        self._refuse_destination(target)
        relative = Containment(self._host.parent).relative(target)
        with root.below(relative.parent.parts, create=create) as directory:
            if decided is not None and directory.identity != decided:
                msg = (
                    f"{self._name} changed while vox held its lock: the "
                    "directory it links into is not the one that was checked; "
                    "refusing to write through it"
                )
                raise ValueError(msg)
            yield directory, relative.name

    @staticmethod
    def _identity(directory: Path) -> tuple[int, int] | None:
        """Return *directory*'s device and inode, from a descriptor it was opened as.

        ``None`` while it is absent: a directory a dangling link will create has
        no identity to compare.
        """
        try:
            with PinnedDirectory.opened(directory, create=False) as opened:
                return opened.identity
        except FileNotFoundError:
            return None

    def _refuse_destination(self, target: Path) -> None:
        """Raise ``ValueError`` if the rule does not accept *target*."""
        rule = self._rule
        self._refuse_inside(target, rule.directories)
        asked = rule.asked_files() if rule.asked_files is not None else ()
        self._refuse_files(target, (*rule.files, *asked))
        if rule.verify is not None:
            rule.verify(target)

    def refuse_inside(
        self,
        directories: tuple[Path, ...],
        action: str,
        *,
        files: tuple[Path, ...] = (),
    ) -> None:
        """Raise ``ValueError`` if the write target is unsafe or vox's own.

        Vox's own is anything inside *directories*, or one of *files*: the
        Markdown import written there would corrupt a file vox writes itself.
        When the host is a link, the refusal ends with the way out: replace
        the link with a regular file and run *action* again.

        Raises:
            ValueError: :meth:`write_target` refuses the host, or the file it
                names lies inside one of *directories* or is one of *files*.
        """
        try:
            target = self.write_target()
            self._refuse_inside(target, directories)
            self._refuse_files(target, files)
        except ValueError as exc:
            if not self._host.is_symlink():
                raise
            msg = (
                f"{exc}; replace the link with a regular file, then run {action} again"
            )
            raise ValueError(msg) from exc

    def _refuse_inside(self, target: Path, directories: tuple[Path, ...]) -> None:
        """Raise ``ValueError`` if *target* is in one of *directories*."""
        for directory in directories:
            if self._lies_in(target, directory):
                msg = (
                    f"{self._host.name!r} links into vox's own directory "
                    f"{str(directory)!r}; refusing to write through it"
                )
                raise ValueError(msg)

    def _refuse_files(self, target: Path, files: tuple[Path, ...]) -> None:
        """Raise ``ValueError`` if *target* is one of *files*."""
        for file in files:
            if self._is_same(target, file):
                msg = (
                    f"{self._host.name!r} links to {str(file)!r}, a file vox "
                    "writes; refusing to write through it"
                )
                raise ValueError(msg)

    @classmethod
    def _is_same(cls, target: Path, file: Path) -> bool:
        """Return whether *target* is *file* under any spelling or by identity."""
        if cls._folded(target) == cls._folded(file.resolve()):
            return True
        return target.exists() and file.exists() and target.samefile(file)

    @classmethod
    def _lies_in(cls, target: Path, directory: Path) -> bool:
        """Return whether *target* is inside *directory* under any spelling.

        A disk that ignores case and normal form opens ``.punt-labs/VOX`` as
        ``.punt-labs/vox``, and resolving a link keeps the link's spelling, so
        the path is compared folded, and then by file identity.
        """
        if cls._folded(target).is_relative_to(cls._folded(directory.resolve())):
            return True
        return Containment(directory).holds(target)

    @staticmethod
    def _folded(path: Path) -> Path:
        """Return *path* in one case and normal form, as such a disk compares it."""
        return Path(FoldedName(str(path)).text)

    @property
    def _name(self) -> str:
        """Return the host's file name, control characters escaped."""
        return repr(self._host.name)[1:-1]

    def _regular(self, target: Path) -> Path:
        """Return *target* unless it exists and is not a regular file.

        A directory (``CLAUDE.md -> docs``, ``CLAUDE.md -> .``) would fail only at
        the final rename, after other files had changed and with the temp file
        placed beside the directory -- outside the checkout for ``-> .``.

        Raises:
            ValueError: *target* exists and is not a regular file.
        """
        if target.exists() and not target.is_file():
            msg = (
                f"{self._name} resolves to {str(target)!r}, which is not a "
                "regular file; refusing to write through it"
            )
            raise ValueError(msg)
        return target

    def _resolved(self) -> Path:
        """Return the file the host link ends at, refusing a loop on the way.

        Strict resolution raises on a loop in any component. Only a target that
        does not exist yet falls back to the non-strict result, which a new
        file is written to. Past a missing directory (``missing/../AGENTS.md``)
        non-strict resolution collapses ``..`` lexically and names a file the
        link never reaches, so a dangling target is refused when that named
        file exists, and when any link in the host's chain climbs with ``..``.

        Raises:
            ValueError: The link loops, cannot be resolved, or dangles past a
                missing directory.
        """
        try:
            return self._host.resolve(strict=True)
        except FileNotFoundError:
            return self._dangling(self._host.resolve())
        except RuntimeError as exc:
            raise ValueError(self._loop) from exc
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError(self._loop) from exc
            msg = (
                f"{self._name} links to a path that cannot be resolved "
                f"({exc.strerror}); refusing to write through it"
            )
            raise ValueError(msg) from exc

    @property
    def _loop(self) -> str:
        """Return the refusal for a link chain that never ends at a file."""
        return f"{self._name} is a symlink loop; refusing to write through it"

    def _dangling(self, target: Path) -> Path:
        """Return the not-yet-existing *target* a dangling link names, or refuse it.

        Raises:
            ValueError: *target* is itself a link, already exists past a missing
                directory, the chain reaching it climbs with ``..``, or a link
                in it names a directory (``AGENTS.md/``).
        """
        if target.is_symlink():
            raise ValueError(self._loop)
        if target.exists():
            msg = (
                f"{self._name} links through a missing directory onto "
                f"{str(target)!r}; refusing to write through it"
            )
            raise ValueError(msg)
        if self._climbs():
            msg = (
                f"{self._name} is a dangling link whose chain contains '..'; "
                "refusing to write through it"
            )
            raise ValueError(msg)
        if self._needs_directory():
            msg = (
                f"{self._name} links to {str(target)!r} through a name ending "
                "in '/' or '.', so it must be a directory; refusing to write a "
                "file there"
            )
            raise ValueError(msg)
        return target

    def _needs_directory(self) -> bool:
        """Return whether a link in the host's chain can only name a directory.

        ``Path`` drops a trailing slash and a trailing ``.``, so the link text
        is read as a string.  The kernel opens ``AGENTS.md/`` and
        ``AGENTS.md/.`` only as a directory: a regular file written there
        would leave the host as dangling as before.  A chain longer than the
        kernel follows counts, since its end cannot be known.
        """
        link = self._host
        for _ in range(self._MAX_HOPS):
            text = self._link_text(link)
            # A last component that is empty (a trailing "/"), "." or ".."
            # names a directory, whatever comes before it.
            if text.rpartition("/")[2] in {"", ".", ".."}:
                return True
            link = link.parent / text
            if not link.is_symlink():
                return False
        return True

    @staticmethod
    def _link_text(link: Path) -> str:
        """Return *link*'s text exactly as stored, a trailing ``/`` included.

        ``Path.readlink`` normalizes the text and drops the slash, so the raw
        call reads the entry by name inside its directory, opened once for
        search only: a directory the user may enter but not list holds a link
        that is just as valid.
        """
        directory = os.open(link.parent, HostLink._SEARCH_ONLY | os.O_DIRECTORY)
        try:
            return os.readlink(link.name, dir_fd=directory)
        finally:
            os.close(directory)

    def _climbs(self) -> bool:
        """Return whether the host's chain meets a ``..`` component anywhere.

        The walk expands every link it passes through, the host's own and any
        directory link inside a target (``CLAUDE.md -> d/new.md`` with
        ``d -> e/missing/..``), one component at a time, as the kernel would.
        A chain longer than the kernel follows counts as climbing, since its
        destination cannot be known either.
        """
        path = self._host.parent.resolve()
        pending = deque([self._host.name])
        hops = 0
        while pending:
            part = pending.popleft()
            if part == "..":
                return True
            candidate = path / part
            if not candidate.is_symlink():
                path = candidate
                continue
            hops += 1
            if hops > self._MAX_HOPS:
                return True
            text = candidate.readlink()
            if text.is_absolute():
                path = Path(text.anchor)
            pending.extendleft(reversed(text.parts[len(text.anchor) > 0 :]))
        return False
