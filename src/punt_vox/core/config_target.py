"""Prepare a settings write in a Git checkout, seeding a nested repo's own config."""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Self, final

from punt_vox.core.config_values import ConfigValues
from punt_vox.core.frontmatter import Frontmatter
from punt_vox.core.local_state_ignore import ensure_local_state_ignored
from punt_vox.core.main_checkout_config import MainCheckoutConfig
from punt_vox.core.seed_notices import SeedNotices
from punt_vox.core.tracked_paths import TrackedSpellingError

__all__ = [
    "CONFIG_PATHS",
    "DEFAULT_CONFIG_DIR",
    "InheritedConfig",
    "RepoConfigTarget",
]

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_DIR = ConfigValues.CONFIG_DIR
CONFIG_PATHS = (DEFAULT_CONFIG_DIR / "vox.md", DEFAULT_CONFIG_DIR / "vox.local.md")
_LOCK_DIR = Path(".punt-labs/local/vox")
_CONFIG_FILES = ("vox.md", "vox.local.md")


@final
class InheritedConfig:
    """The optional config directory a repo reads from above its own root.

    A repo with no ``.punt-labs/vox/`` config of its own reads its
    workspace's.  A setting write from inside it must not edit that shared
    config, so :meth:`seed` copies it into the repo, after which only the
    written setting differs and the repo reads its own copy.
    """

    __slots__ = ("_files",)

    _files: tuple[Path, ...]  # Empty for ignore-only setup with no config to copy.

    # *source* is None when the repo inherits nothing: absence is the contract.
    def __new__(cls, source: Path | None) -> Self:
        """Wrap the inherited config directory *source*, if one exists."""
        self = super().__new__(cls)
        self._files = tuple(map(source.joinpath, _CONFIG_FILES)) if source else ()
        return self

    def seed(self, checkout: Path, own: Path) -> None:
        """Ignore local state and seed *own* with any inherited files.

        *checkout* is the top of the Git checkout that holds *own*, which may
        sit below it (``<checkout>/packages/app/.punt-labs/vox``).  The whole
        checkout decides whether the local state is already ignored; a rule
        that is missing goes in the ``.gitignore`` beside *own*'s
        ``.punt-labs`` directory, where it covers that config and no other.

        The copies are staged in a sibling directory and renamed into place,
        so an interrupted or failed seed never leaves *own* with only some of
        them, nor a stray staging directory.
        When *own* already exists without config (say, only the ``enabled``
        marker) each copy is linked in on its own, never replacing a file a
        concurrent writer created first.  The ``.gitignore`` gains vox's
        local-state rules before any copy lands, so the copied
        ``vox.local.md`` is never committed.

        Which failures of that step stop the seed:

        * Seeding goes on when git cannot say whether the state is ignored
          (it failed or timed out), when the ``.gitignore`` is one vox will
          not edit (a symlink, or not UTF-8), or when the rules are there but
          another rule re-includes the file.  The config is still seeded, so
          a setting can be changed in a repository whose git is broken.  The
          reason is logged and reported through :class:`SeedNotices`.
        * Seeding aborts on any ``OSError``: another process holding the
          ``.gitignore`` lock (``TimeoutError``, the caller should retry), or
          a ``.gitignore`` or directory that cannot be created, read or
          replaced.  Nothing is copied.
        * Seeding aborts when git tracks ``vox.local.md`` only under another
          spelling (``VOX.local.md``).  That entry may be a different file or
          this one, so the setting would land either in a new file no rule
          ignores or in a tracked one.  Nothing is copied or written.

        Raises:
            OSError: The ignore step or a copy failed as described above.
            TrackedSpellingError: The local state is tracked only
                under another spelling; the message names it.
        """
        self._ignore_local_state(checkout, own)
        if self._files:
            self._copy_inherited(own)

    @staticmethod
    def _ignore_local_state(checkout: Path, own: Path) -> None:
        """Ensure vox's ignore rules, reporting a rule that could not be made.

        Raises:
            OSError: As for :meth:`seed`.
            TrackedSpellingError: As for :meth:`seed`; a refusal, never a notice.
        """
        try:
            ensure_local_state_ignored(checkout, own)
        except TrackedSpellingError:
            raise
        except ValueError as exc:
            notice = f"vox.local.md left trackable: {exc}"
            logger.warning("%s", notice)
            SeedNotices.report(notice)

    def _copy_inherited(self, own: Path) -> None:
        """Stage the inherited files that exist and move them into *own*."""
        own.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".vox-seed-", dir=own.parent, ignore_cleanup_errors=True
        ) as directory:
            staging = Path(directory)
            for file in self._files:
                with contextlib.suppress(FileNotFoundError):
                    shutil.copy2(file, staging / file.name)
            self._carry_main_checkout(staging / "vox.local.md")
            self._move_into(staging, own)

    def _carry_main_checkout(self, local: Path) -> None:
        """Add the values a worktree inherits from its main checkout to *local*.

        The copy reads the same files the source does, but a worktree's
        inherited layer is not among them; without it the new config would
        silently revert those values.  Only keys the copy lacks are added,
        and a copy that is not a closed frontmatter file is left as it is.
        """
        inherited = MainCheckoutConfig(self._files[0].parent).personal()
        missing = self._missing_keys(local, inherited) if inherited else {}
        if missing:
            Frontmatter(local).write_private_fields(missing)

    def _missing_keys(self, local: Path, inherited: dict[str, str]) -> dict[str, str]:
        """Return the inherited fields *local* lacks; none if it is not editable."""
        own, cause = self._read_copy(local)
        if own is None:
            logger.warning(
                "Not merging inherited settings into %s: %s",
                self._files[1],  # the source, not the staging copy
                cause,
            )
            return {}
        # The copy sits over the main checkout, so a provider it switches takes
        # the main checkout's model and voice with it, as in a merged read.
        carried = dict(inherited)
        ConfigValues.overlay(carried, own)
        return {k: carried[k] for k in carried.keys() - own.keys()}

    @staticmethod
    def _read_copy(local: Path) -> tuple[dict[str, str] | None, str]:
        """Return the copy's fields, or None with the cause it cannot be edited."""
        try:
            own = Frontmatter(local).closed_fields()
        except (OSError, UnicodeDecodeError) as exc:
            return None, InheritedConfig._cause(exc)
        return own, "not a closed frontmatter file"

    @staticmethod
    def _cause(exc: OSError | UnicodeDecodeError) -> str:
        """Name why a read failed, never quoting the file's text."""
        # A decode error's message quotes the offending bytes; its reason does not.
        if isinstance(exc, UnicodeDecodeError):
            return exc.reason
        return exc.strerror or type(exc).__name__

    @staticmethod
    def _move_into(staging: Path, own: Path) -> None:
        """Rename *staging* to *own*, or link its files into an existing *own*."""
        with contextlib.suppress(OSError):
            staging.rename(own)
            return
        for copy in staging.iterdir():
            with contextlib.suppress(FileExistsError):
                os.link(copy, own / copy.name)


@final
class RepoConfigTarget:
    """A checkout's own settings directory, or the destination for a new one."""

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Bind a resolved Git root."""
        self = super().__new__(cls)
        self._root = root
        return self

    def prepare(self, found: Path | None) -> Path:
        """Reuse the config at *found* if local, otherwise prepare a new one.

        Raises:
            PermissionError: The destination resolves outside the checkout.
        """
        if found is not None and found.is_relative_to(self._root):
            # Every write asks git again whether the local state is ignored:
            # an earlier write may have been unable to ask, and a hook may
            # have created the file since without asking at all.
            if found.resolve() == found:
                self._check_contained(found.parent.parent / _LOCK_DIR)
                InheritedConfig(None).seed(self._root, found)
            return found
        paths = (DEFAULT_CONFIG_DIR, *CONFIG_PATHS, _LOCK_DIR)
        self._check_contained(*(self._root / path for path in paths))
        own = self._root / DEFAULT_CONFIG_DIR
        InheritedConfig(found).seed(self._root, own)
        return own

    def _check_contained(self, *paths: Path) -> None:
        """Reject paths that resolve outside the checkout, even if absent."""
        for path in paths:
            if not path.resolve().is_relative_to(self._root):
                msg = "Vox config destination is outside the Git checkout"
                raise PermissionError(errno.EPERM, msg, path)
