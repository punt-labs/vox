"""Cross-platform per-repo and user-content directory resolution."""

from __future__ import annotations

import logging
import os
import re
import sys
from itertools import product
from pathlib import Path
from typing import TYPE_CHECKING

from punt_vox.config_target import (
    CONFIG_PATHS,
    DEFAULT_CONFIG_DIR as DEFAULT_CONFIG_DIR,
    RepoConfigTarget,
)
from punt_vox.config_values import ConfigValues
from punt_vox.git_checkout import GitCheckout
from punt_vox.paths import config_dir as _global_config_dir

if TYPE_CHECKING:
    from collections.abc import Iterator

logger = logging.getLogger(__name__)

_XDG_MUSIC_SETTING = re.compile(r'^XDG_MUSIC_DIR="([^"]*)"', re.MULTILINE)


def _ancestors(start: Path | None) -> tuple[Path, ...]:
    """*start* (default: cwd), resolved, followed by each of its parents."""
    path = (start or Path.cwd()).resolve()
    return (path, *path.parents)


def find_repo_root(start: Path | None = None) -> Path | None:
    """Walk up from *start* (default: cwd) to find a git repo root."""
    return next((p for p in _ancestors(start) if (p / ".git").exists()), None)


def find_repo_name(start: Path) -> str | None:
    """Return the repository's name for *start*, the same from any worktree.

    The name comes from the git common directory, so a linked worktree named
    after its branch still reports the repository it belongs to, not its own
    folder.  ``None`` when *start* is not inside a git repo; there is no
    default start, so a caller without a directory cannot get the process's own.

    Raises:
        GitLayoutError: the repo's git metadata is unreadable or dangling.
    """
    root = find_repo_root(start)
    return None if root is None else GitCheckout(root).repo_name()


def _config_files(start: Path | None) -> tuple[Path, ...]:
    """Every ``vox.md`` / ``vox.local.md`` path from *start* upward, nearest first."""
    return tuple(base / name for base, name in product(_ancestors(start), CONFIG_PATHS))


def _existing_config_dirs(start: Path | None) -> Iterator[Path]:
    """Yield, nearest first, each directory holding a ``vox.md`` or ``vox.local.md``."""
    for path in _config_files(start):
        if _is_present(path):
            yield path.parent


def _is_present(path: Path) -> bool:
    """Return whether a config file is here, even if it cannot be read.

    An unreadable ancestor must not hide a nearer config, so a path that cannot
    be stat'ed is absent -- unless it is a link, whose target cannot be entered:
    that is this repo's own config, found here so the reader refuses or reports
    it instead of falling back to another repo's.
    """
    try:
        return path.exists()
    except OSError:
        return _is_link(path)


def find_config_dir(start: Path | None = None) -> Path | None:
    """Walk up from *start* (default: cwd) to find ``.punt-labs/vox/``.

    Returns the directory if either ``vox.md`` or ``vox.local.md``
    exists inside it.  No legacy fallback.  A repo with no config of its
    own inherits the nearest one above it (e.g. its workspace's).  The
    per-user global directory never counts: a walk that climbs through
    ``$HOME`` would otherwise take it for a repo's own, and a write from any
    directory under ``$HOME`` would land there.  :func:`resolve_config_dir`
    is the one route to it.  The exception is a git repo rooted at ``$HOME``
    itself: its ``.punt-labs/vox`` is both the global dir and that repo's own.
    """
    global_dir = _global_config_dir().resolve()
    root = find_repo_root(start)
    home_repo_dir = None if root is None else (root / DEFAULT_CONFIG_DIR).resolve()

    def is_global_not_repos_own(d: Path) -> bool:
        resolved = d.resolve()
        return resolved == global_dir and resolved != home_repo_dir

    found = (d for d in _existing_config_dirs(start) if not is_global_not_repos_own(d))
    return next(found, None)


def _warn_of_dangling_configs(start: Path | None) -> None:
    """Name each config path from *start* upward that is a symlink to nothing.

    Never raises: this is a diagnostic, and an ancestor it cannot stat (a
    permission error) is skipped so a readable nearer config still wins.  Each
    path is named once per process, not on every config read.
    """
    for path in filter(_is_dangling, _config_files(start)):
        ConfigValues.warn_once(
            path,
            "dangling",
            "vox config %s is a dangling symlink; ignoring it",
            path,
        )


def _is_link(path: Path) -> bool:
    """Return whether *path* is itself a symlink; an unstattable one is not."""
    try:
        return path.is_symlink()
    except OSError:
        return False


def _is_dangling(path: Path) -> bool:
    """Return whether *path* is a symlink to nothing; an unstattable one is not."""
    try:
        return path.is_symlink() and not path.exists()
    except OSError:
        return False


def resolve_config_dir(start: Path | None = None) -> Path:
    """Return the config directory a read from *start* uses.

    The nearest ``.punt-labs/vox/`` above *start*, else the per-user global
    ``~/.punt-labs/vox``.  Never a path relative to the working directory: a
    read from outside any repo must see the same settings from every cwd.

    A config path that is a symlink to nothing does not exist as far as the
    walk can tell, so a repo whose config link broke would silently read the
    global one instead.  Each such path is named in a WARNING.
    """
    _warn_of_dangling_configs(start)
    if (found := find_config_dir(start)) is not None:
        return found
    chosen = _global_config_dir()
    logger.debug("no vox config above %s; using %s", start or Path.cwd(), chosen)
    return chosen


def writable_config_dir(start: Path | None = None) -> Path:
    """Return the config directory a setting write from *start* lands in.

    Inside a git repo, reuse an existing config path, including a symlinked
    config, and protect first writes of local state. If there isn't a config,
    write to the repo root's
    ``.punt-labs/vox/``, seeding it from any config inherited from above the
    repo. Outside a git repo, write where :func:`find_config_dir` finds a
    config, else to ``.punt-labs/vox/`` under *start* (default: the
    working directory), as an absolute path: a write
    never lands in the global directory, which only reads fall back to.

    Raises:
        PermissionError: A new repository config resolves outside the checkout.
    """
    found = find_config_dir(start)
    root = find_repo_root(start)
    if root is None:
        # Absolute and taken from *start* now, so a later chdir never moves the
        # store a caller holds.
        return found or (start or Path.cwd()).resolve() / DEFAULT_CONFIG_DIR
    return RepoConfigTarget(root).prepare(found)


def _read_xdg_music_dir() -> Path | None:
    """Read XDG_MUSIC_DIR from the current user's XDG file.

    Return None if the file is missing, unreadable, or not UTF-8, or if the
    key isn't found.
    """
    home = Path.home()
    try:
        text = (home / ".config" / "user-dirs.dirs").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    match = _XDG_MUSIC_SETTING.search(text)
    # Expand $HOME -- the only variable XDG user-dirs.dirs uses
    return Path(match.group(1).replace("$HOME", str(home))) if match else None


def _resolve_music_dir() -> Path:
    r"""Resolve the platform-standard music directory.

    Linux:   $XDG_MUSIC_DIR from ~/.config/user-dirs.dirs,
             fallback ~/Music
    macOS:   ~/Music
    Windows: %USERPROFILE%\Music
    """
    xdg = _read_xdg_music_dir() if sys.platform == "linux" else None
    # Cross-platform fallback: ~/Music exists on macOS by default,
    # is the conventional location on Linux, and is the standard
    # media library on Windows.
    return xdg or Path.home() / "Music"


def default_output_dir() -> Path:
    """Resolve the default output directory for saved audio.

    Resolution order:
    1. VOX_OUTPUT_DIR env var (explicit override)
    2. ~/Music/vox/ (platform-standard)
    """
    env_dir = os.environ.get("VOX_OUTPUT_DIR")
    return Path(env_dir) if env_dir else _resolve_music_dir() / "vox"
