"""The main checkout's ``vox.local.md``, which a linked worktree follows."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_values import ConfigValues
from punt_vox.core.frontmatter import Frontmatter
from punt_vox.core.git_checkout import GitCheckout, GitLayoutError

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.settings_problems import SettingsProblems

logger = logging.getLogger(__name__)

_LOCAL_FILENAME = "vox.local.md"


@final
class MainCheckoutConfig:
    """The personal fields a linked worktree inherits from its main checkout.

    A worktree's tracked files come from its commit, so it never sees the
    gitignored ``vox.local.md`` the user keeps in the main checkout.  The path
    is resolved once, through git's common directory, at the same place
    relative to the checkout root as this tree's own config.  The file is then
    read by the reader every other config file uses.  Anything
    short of a regular file there -- not a worktree, a bare layout, a missing
    file, a pipe -- yields no fields, so the next layer applies.
    """

    __slots__ = ("_local",)

    # None: nothing to inherit (not a worktree, or a layout git cannot read).
    _local: Frontmatter | None

    def __new__(cls, config_dir: Path) -> Self:
        """Resolve the main checkout of the repo whose config is *config_dir*."""
        self = super().__new__(cls)
        path = cls._resolve(config_dir)
        self._local = None if path is None else Frontmatter(path)
        return self

    def personal(
        self,
        problems: SettingsProblems | None = None,  # None: nobody asked what failed.
    ) -> dict[str, str]:
        """Return the main checkout's personal fields, values made valid.

        Never raises, for any caller: a file in a different checkout must not
        freeze a panel or stop a hook.  An unreadable, undecodable or unclosed
        file logs one WARNING naming it and reads as empty, so the next layer
        applies; *problems*, when given, is told of it too.
        """
        local = self._local
        if local is None:
            return {}
        try:
            fields = local.read_snapshot()
        except (OSError, UnicodeDecodeError) as exc:
            if problems is not None:
                problems.note(exc)
            ConfigValues.warn_once(
                local.path,
                "unreadable",
                "Config unreadable, ignoring it: %s (%s)",
                local.path,
                exc,
            )
            return {}
        return ConfigValues.valid(fields, ConfigValues.PERSONAL_KEYS, local.path)

    @staticmethod
    def _resolve(config_dir: Path) -> Path | None:
        """Return the main checkout's local file for a linked worktree."""
        # A relative config dir (the ConfigStore fallback) has no ancestors to
        # walk; its place in the checkout is relative to the working directory.
        config_dir = config_dir.absolute()
        root = MainCheckoutConfig._repo_root(config_dir)
        main = None if root is None else MainCheckoutConfig._main_of(root)
        if root is None or main is None:
            return None
        return main / config_dir.relative_to(root) / _LOCAL_FILENAME

    @staticmethod
    def _repo_root(config_dir: Path) -> Path | None:
        """Return the checkout root above a ``.punt-labs/vox`` directory."""
        relative = ConfigValues.CONFIG_DIR
        if config_dir.parts[-len(relative.parts) :] != relative.parts:
            return None
        # The config may sit below the repo root; find the root, keep the path.
        base = config_dir.parents[len(relative.parts) - 1]
        return next((p for p in (base, *base.parents) if (p / ".git").exists()), None)

    @staticmethod
    def _main_of(root: Path) -> Path | None:
        """Return the main checkout of the worktree at *root*, if it is one."""
        try:
            return GitCheckout(root).main_checkout()
        except (OSError, ValueError) as exc:
            # GitLayoutError carries a fixed cause; any other error is named by type.
            cause = str(exc) if isinstance(exc, GitLayoutError) else type(exc).__name__
            logger.warning(
                "main checkout lookup failed for %s (%s); reading this tree only",
                root,
                cause,
            )
            return None
