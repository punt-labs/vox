"""Tests for DeferredRefresh: the newest refresh asked for during a stall."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from punt_vox.daemon.music_player import deferred_refresh as deferred_refresh_module
from punt_vox.daemon.music_player.deferred_refresh import DeferredRefresh

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


class TestTake:
    def test_nothing_waits_at_first(self) -> None:
        assert DeferredRefresh().take() is None

    def test_it_returns_the_newest_deferral_once(self, album_of: AlbumFactory) -> None:
        one = album_of("aa11bb")
        two = album_of("cc22dd")
        deferred = DeferredRefresh()
        deferred.defer((one,), 1.0)
        deferred.defer((one, two), 2.0)

        assert deferred.take() == (one, two)
        assert deferred.take() is None


class TestDeferLogging:
    def test_the_first_is_a_warning_naming_how_long_the_read_has_been_stuck(
        self, album_of: AlbumFactory, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG, logger=deferred_refresh_module.__name__):
            DeferredRefresh().defer((album_of("aa11bb"),), 7.5)

        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert "7.5s" in record.getMessage()

    def test_later_ones_inside_the_interval_are_debug(
        self, album_of: AlbumFactory, caplog: pytest.LogCaptureFixture
    ) -> None:
        deferred = DeferredRefresh()
        deferred.defer((album_of("aa11bb"),), 1.0)
        caplog.clear()

        with caplog.at_level(logging.DEBUG, logger=deferred_refresh_module.__name__):
            deferred.defer((album_of("aa11bb"),), 2.0)

        assert [r.levelno for r in caplog.records] == [logging.DEBUG]

    def test_one_after_the_interval_warns_again(
        self,
        album_of: AlbumFactory,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(deferred_refresh_module, "_WARNING_INTERVAL_SECONDS", 0.0)
        deferred = DeferredRefresh()
        deferred.defer((album_of("aa11bb"),), 1.0)
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger=deferred_refresh_module.__name__):
            deferred.defer((album_of("aa11bb"),), 2.0)

        assert [r.levelno for r in caplog.records] == [logging.WARNING]

    def test_the_first_after_a_resume_warns_again(
        self, album_of: AlbumFactory, caplog: pytest.LogCaptureFixture
    ) -> None:
        deferred = DeferredRefresh()
        deferred.defer((album_of("aa11bb"),), 1.0)
        deferred.take()
        caplog.clear()

        with caplog.at_level(logging.WARNING, logger=deferred_refresh_module.__name__):
            deferred.defer((album_of("aa11bb"),), 1.0)

        assert [r.levelno for r in caplog.records] == [logging.WARNING]
