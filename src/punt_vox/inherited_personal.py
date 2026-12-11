"""The personal preferences a tree inherits beneath its own ``vox.local.md``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.config_values import ConfigValues
from punt_vox.frontmatter import Frontmatter

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.main_checkout_config import MainCheckoutConfig

__all__ = ["InheritedPersonal"]

_LOCAL_FILENAME = "vox.local.md"


@final
class InheritedPersonal:
    """The user's global ``vox.local.md``, then the main checkout's.

    A repo reads the global ``vox.md`` until it has its own; the same must hold
    for the user's personal choices, or the first local write (``vox notify``)
    would hide a provider or voice kept only in the global ``vox.local.md``.
    Only ``PERSONAL_KEYS`` pass through: mood and log level stay per tree.
    """

    __slots__ = ("_local", "_main")

    # None: this store is not a repo's, so there is no global layer beneath it.
    _local: Frontmatter | None
    # The linked worktree's main checkout; its values win over the global ones.
    _main: MainCheckoutConfig

    def __new__(cls, global_dir: Path | None, main: MainCheckoutConfig) -> Self:
        """Bind the global config directory (``None`` for none) and main checkout."""
        self = super().__new__(cls)
        self._main = main
        self._local = (
            None if global_dir is None else Frontmatter(global_dir / _LOCAL_FILENAME)
        )
        return self

    def layers(self) -> tuple[dict[str, str], dict[str, str]]:
        """Return the global layer and the main checkout's, least specific first.

        Kept apart: a provider change in either must reach the layers above.
        """
        return self._global_fields(), self._main.personal()

    def _global_fields(self) -> dict[str, str]:
        """Return the global file's valid personal fields; empty if unreadable.

        Never raises: a file the user cannot open (an untraversable directory)
        logs one WARNING naming it and reads as empty, so the next layer applies.
        """
        local = self._local
        if local is None:
            return {}
        try:
            fields = local.read_snapshot()
        except (OSError, UnicodeDecodeError) as exc:
            ConfigValues.warn_once(
                local.path,
                "unreadable",
                "Config unreadable, ignoring it: %s (%s)",
                local.path,
                exc,
            )
            return {}
        return ConfigValues.valid(fields, ConfigValues.PERSONAL_KEYS, local.path)
