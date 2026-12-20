"""Tests for tag selection's live album reads and fault boundaries."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from punt_vox.daemon.programs.album_tag_matches import AlbumTagMatches
from punt_vox.daemon.programs.album_tags import TagQuery
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore

from .conftest import seed_album

if TYPE_CHECKING:
    from pathlib import Path


class TestAlbumTagMatches:
    def test_a_manifest_replaced_by_a_directory_plays_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        locator = seed_album(tmp_path, 1)
        store = FilesystemProgramStore(tmp_path)
        matches = AlbumTagMatches(store.scan(), TagQuery(style="techno"))
        path = tmp_path / locator / "manifest.json"
        path.unlink()
        path.mkdir()

        selection = matches.select()  # reads nothing until playback picks
        with caplog.at_level(logging.ERROR):
            assert selection.playable_pool() == ()
        assert any(
            r.levelno == logging.ERROR and "manifest is not a regular file" in r.message
            for r in caplog.records
        )

    def test_select_skips_an_album_lost_during_open(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        locator = seed_album(tmp_path, 1)
        store = FilesystemProgramStore(tmp_path)
        matches = AlbumTagMatches(store.scan(), TagQuery(style="techno"))

        with patch(
            "punt_vox.daemon.programs.album_manifest_file.os",
            O_RDONLY=os.O_RDONLY,
            O_NOFOLLOW=os.O_NOFOLLOW,
        ) as manifest_os:
            manifest_os.open.side_effect = FileNotFoundError("manifest disappeared")
            assert not matches.select()

        manifest_os.open.assert_called_once_with(
            tmp_path / locator / "manifest.json", os.O_RDONLY | os.O_NOFOLLOW
        )
        assert (
            "punt_vox.daemon.programs.selection_shelf",
            logging.WARNING,
            f"skipping missing album a3f1c9: no saved album at directory {locator!r}",
        ) in caplog.record_tuples

    def test_an_unreadable_album_plays_nothing(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1)
        store = FilesystemProgramStore(tmp_path)
        selection = AlbumTagMatches(store.scan(), TagQuery(style="techno")).select()

        with patch.object(
            FilesystemProgramStore, "open", side_effect=PermissionError("read")
        ):
            assert selection.playable_pool() == ()

    def test_a_bug_in_the_read_is_not_treated_as_absence(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1)
        store = FilesystemProgramStore(tmp_path)
        selection = AlbumTagMatches(store.scan(), TagQuery(style="techno")).select()

        with (
            patch.object(FilesystemProgramStore, "open", side_effect=KeyError("read")),
            pytest.raises(KeyError, match="read"),
        ):
            selection.playable_pool()  # the read happens when playback picks
