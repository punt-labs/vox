"""Removing an album whose folder was copied or renamed: only that folder goes."""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

import pytest
from programs.conftest import QuietProducer, seed_album

from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore

from .daemon import running

if TYPE_CHECKING:
    from pathlib import Path

_ID = "a3f1c9"


def _plain(root: Path, name: str) -> Path:
    """Put the album in a folder whose name says nothing of its id."""
    return (root / seed_album(root, 1, 2, album_id=_ID)).rename(root / name)


def _names(root: Path) -> list[str]:
    return sorted(path.name for path in root.iterdir())


@pytest.mark.parametrize("copy", ["Mix 2", "A Mix", f"mix-{_ID}"])
async def test_a_copy_with_the_same_id_stays(tmp_path: Path, copy: str) -> None:
    mix = _plain(tmp_path, "Mix")
    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.listed()
        shutil.copytree(mix, tmp_path / copy)
        reply = await daemon.remove(_ID)
        assert (reply, _names(tmp_path)) == ("removed", [copy])


@pytest.mark.parametrize("linked", [False, True])
async def test_a_rename_during_the_removal_is_followed_past_a_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, linked: bool
) -> None:
    mix = _plain(tmp_path, "Mix")
    original = FilesystemProgramStore.delete

    def renaming(store: FilesystemProgramStore, directory: str) -> None:
        if mix.is_dir():  # the rename lands between the look and the deletion
            mix.rename(tmp_path / "Renamed")
        original(store, directory)

    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.listed()
        copier = _link if linked else shutil.copy2
        shutil.copytree(mix, tmp_path / "Mix 2", copy_function=copier)
        monkeypatch.setattr(FilesystemProgramStore, "delete", renaming)
        reply = await daemon.remove(_ID)
        assert (reply, _names(tmp_path)) == ("removed", ["Mix 2"])


def _link(source: str, target: str) -> str:
    """Copy as ``cp -l`` does: the copy shares the original's file."""
    os.link(source, target)
    return target


async def test_a_copy_that_lands_during_the_removal_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mix = _plain(tmp_path, "Mix")
    original = FilesystemProgramStore.delete

    def copying(store: FilesystemProgramStore, directory: str) -> None:
        if mix.is_dir():
            shutil.copytree(mix, tmp_path / "Mix 2")
        original(store, directory)

    async with running(tmp_path, QuietProducer()) as daemon:
        await daemon.listed()
        monkeypatch.setattr(FilesystemProgramStore, "delete", copying)
        reply = await daemon.remove(_ID)
        assert (reply, _names(tmp_path)) == ("removed", ["Mix 2"])
