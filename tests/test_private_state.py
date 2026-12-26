"""Tests for punt_vox.daemon.private_state -- private directories for state files."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from punt_vox.daemon.private_state import ensure_private_tree

if TYPE_CHECKING:
    import pytest


def _mode(path: Path) -> int:
    """Return the world/group permission bits of *path* (0 means private)."""
    return path.stat().st_mode & 0o077


class TestEnsurePrivateTree:
    """Every ancestor the guard creates lands 0o700; the parent is re-tightened."""

    def test_creates_missing_ancestors_private(self, tmp_path: Path) -> None:
        target = tmp_path / "a" / "b" / "c" / "state.log"
        ensure_private_tree(target)
        for created in (tmp_path / "a", tmp_path / "a" / "b", target.parent):
            assert created.is_dir()
            assert _mode(created) == 0

    def test_tightens_loose_existing_parent(self, tmp_path: Path) -> None:
        """A parent a peer created group/other-readable is forced 0o700."""
        parent = tmp_path / "logs"
        parent.mkdir()
        parent.chmod(0o755)
        ensure_private_tree(parent / "state.log")
        assert _mode(parent) == 0

    def test_survives_peer_creating_ancestor_mid_walk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A peer winning the race between ``exists()`` and ``mkdir`` is absorbed.

        ``_missing_ancestors`` is computed up front, so a directory it plans to
        create can be created by a peer before this process's own ``mkdir``
        runs. Without ``exist_ok=True`` that ``mkdir`` raises
        ``FileExistsError``, which ``record()`` swallows as ``OSError`` --
        silently dropping the trace even though the directory now exists and the
        append would succeed. ``exist_ok=True`` absorbs the loss; the following
        chmod still lands the peer-created dir at 0o700.
        """
        target = tmp_path / "a" / "b" / "state.log"
        real_mkdir = Path.mkdir

        def racing_mkdir(self: Path, *args: object, **kwargs: object) -> None:
            if not self.exists():  # a peer wins the race, with loose perms
                real_mkdir(self)
            real_mkdir(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(Path, "mkdir", racing_mkdir)
        ensure_private_tree(target)  # no FileExistsError
        for directory in (tmp_path / "a", target.parent):
            assert directory.is_dir()
            assert _mode(directory) == 0  # peer's loose dir was still tightened

    def test_second_ensure_is_a_noop(self, tmp_path: Path) -> None:
        """Calling ensure_private_tree twice must not raise on the second pass."""
        target = tmp_path / "a" / "b" / "state.log"
        ensure_private_tree(target)
        ensure_private_tree(target)  # every ancestor now exists -- must not raise
        assert _mode(target.parent) == 0

    def test_swallows_chmod_denial(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A dir we can append to but can't chmod does not abort the tighten.

        The 0o700 hardening is defense-in-depth; a ``chmod`` we lack rights for
        (a dir another user owns in a shared setup) is logged and swallowed so
        the caller's write is never blocked by best-effort hardening.
        """
        parent = tmp_path / "logs"
        parent.mkdir()

        def deny_chmod(_self: object, _mode: int) -> None:
            raise PermissionError(1, "Operation not permitted")

        monkeypatch.setattr(Path, "chmod", deny_chmod)
        ensure_private_tree(parent / "state.log")  # no exception
