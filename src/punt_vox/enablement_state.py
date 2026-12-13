"""Effective per-repo enablement state.

One authoritative resolver (:class:`EnablementState`) reads the four
enablement markers from the git root and returns the effective state plus
the deciding file (``tool-enable-disable.md`` § 2.7 / TED-24). Every
consumer -- hooks, MCP tools, ``vox status``, and ``vox doctor`` -- calls
this resolver rather than re-deriving state.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self, final

from punt_vox.dirs import find_repo_root

__all__ = [
    "EffectiveEnablement",
    "EnablementScope",
    "EnablementState",
    "EnablementStatus",
]

type EnablementScope = Literal["project", "local"]
type EnablementStatus = Literal[
    "enabled_project",
    "enabled_local",
    "disabled_local",
    "opted_out",
    "dormant",
    "absent",
]

_SHARED_DIR = Path(".punt-labs") / "vox"
_LOCAL_DIR = Path(".punt-labs") / "local" / "vox"


@dataclass(frozen=True, slots=True)
class EffectiveEnablement:
    """Result of evaluating vox's enablement markers in one repository."""

    on: bool
    status: EnablementStatus
    deciding_file: Path | None
    shared_guide_loads: bool = False


@final
class EnablementState:
    """Resolve vox's effective enablement state from a repository's markers."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create an enablement state resolver."""
        return super().__new__(cls)

    @classmethod
    def resolve(cls, repo_root: Path) -> EffectiveEnablement:
        """Evaluate the four enablement markers under *repo_root*.

        Precedence (TED-24):
        1. ``.punt-labs/vox/opt-out`` -> off (``opted_out``)
        2. ``.punt-labs/local/vox/disabled`` -> off (``disabled_local``)
        3. ``.punt-labs/vox/enabled`` -> on (``enabled_project``)
        4. ``.punt-labs/local/vox/enabled`` -> on (``enabled_local``)
        5. ``.punt-labs/vox/`` directory present -> off (``dormant``)
        6. Otherwise -> off (``absent``)
        """
        shared_dir = repo_root / _SHARED_DIR
        local_dir = repo_root / _LOCAL_DIR
        shared_enabled = shared_dir / "enabled"
        # Each row: marker, effective state, status, whether the shared guide loads.
        precedence: tuple[tuple[Path, bool, EnablementStatus, bool], ...] = (
            (shared_dir / "opt-out", False, "opted_out", False),
            (
                local_dir / "disabled",
                False,
                "disabled_local",
                cls._is_regular_file(shared_enabled),
            ),
            (shared_enabled, True, "enabled_project", True),
            (local_dir / "enabled", True, "enabled_local", False),
        )
        for marker, on, status, shared_guide_loads in precedence:
            if cls._is_regular_file(marker):
                return EffectiveEnablement(
                    on=on,
                    status=status,
                    deciding_file=marker,
                    shared_guide_loads=shared_guide_loads,
                )
        return EffectiveEnablement(
            on=False,
            status="dormant" if cls._is_dir(shared_dir) else "absent",
            deciding_file=None,
        )

    @classmethod
    def audited_scopes(cls, repo_root: Path) -> tuple[EnablementScope, ...]:
        """Return the scopes whose own marker is on, as Punt Kit audits them.

        Unlike :meth:`resolve`, which picks one winner, both scopes can be
        on: the shared scope when its ``enabled`` marker is and the repository
        is not opted out, the personal scope when its own ``enabled`` marker is
        and no ``disabled`` marker turns it off. A symlinked marker is absent,
        as it is for :meth:`resolve`.
        """
        shared_dir = repo_root / _SHARED_DIR
        if cls._is_regular_file(shared_dir / "opt-out"):
            return ()
        is_on: dict[EnablementScope, bool] = {
            "project": cls._is_regular_file(shared_dir / "enabled"),
            "local": cls._personal_on(repo_root / _LOCAL_DIR),
        }
        return tuple(scope for scope, on in is_on.items() if on)

    @classmethod
    def _personal_on(cls, local_dir: Path) -> bool:
        """Return whether the personal scope's own markers turn it on."""
        return cls._is_regular_file(local_dir / "enabled") and not (
            cls._is_regular_file(local_dir / "disabled")
        )

    @staticmethod
    def _is_regular_file(path: Path) -> bool:
        """Return whether *path* is an existing regular file; a symlink is absent."""
        try:
            return path.is_file() and not path.is_symlink()
        except OSError:
            return False

    @staticmethod
    def _is_dir(path: Path) -> bool:
        """Return whether *path* is an existing directory; unreadable is absent."""
        try:
            return path.is_dir()
        except OSError:
            return False

    @classmethod
    def resolve_cwd(cls, start: Path | None = None) -> EffectiveEnablement | None:
        """Resolve effective enablement for the git repo enclosing *start*.

        Returns ``None`` when *start* (default: cwd) is outside a git repo.
        """
        root = find_repo_root(start)
        if root is None:
            return None
        return cls.resolve(root)

    @classmethod
    def enabled_config_dir(cls, start: Path | None = None) -> Path | None:
        """Return ``<repo>/.punt-labs/vox`` if *start* is in an enabled repo."""
        root = find_repo_root(start)
        if root is not None and cls.resolve(root).on:
            return root / _SHARED_DIR
        return None
