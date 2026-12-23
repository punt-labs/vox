"""Tests for the unreadable-album log: once per fault, and again when it changes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, NamedTuple, cast

from punt_vox.daemon.programs.unreadable_log import UnreadableLog

if TYPE_CHECKING:
    import pytest

    from punt_vox.daemon.programs.catalog import Album


class _Id(NamedTuple):
    value: str


class _Folder(NamedTuple):
    """The two fields of an album the log reads: its id and where it lives."""

    id: _Id
    locator: str


def _album(album_id: str, locator: str) -> Album:
    return cast("Album", _Folder(_Id(album_id), locator))


def test_a_new_fault_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    log = UnreadableLog()
    with caplog.at_level(
        logging.ERROR, logger="punt_vox.daemon.programs.unreadable_log"
    ):
        log.report(_album("a1", "album-a1"), "bad json")
        log.report(_album("a1", "album-a1"), "bad json")
    assert len(caplog.records) == 1
    assert "album-a1" in caplog.records[0].getMessage()


def test_a_changed_error_is_logged_again(caplog: pytest.LogCaptureFixture) -> None:
    log = UnreadableLog()
    with caplog.at_level(
        logging.ERROR, logger="punt_vox.daemon.programs.unreadable_log"
    ):
        log.report(_album("a1", "album-a1"), "bad json")
        log.report(_album("a1", "album-a1"), "missing key")
    assert [r.getMessage().endswith("missing key") for r in caplog.records] == [
        False,
        True,
    ]


def test_clear_makes_the_same_fault_news_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = UnreadableLog()
    with caplog.at_level(
        logging.ERROR, logger="punt_vox.daemon.programs.unreadable_log"
    ):
        log.report(_album("a1", "album-a1"), "bad json")
        log.clear(_album("a1", "album-a1"))
        log.report(_album("a1", "album-a1"), "bad json")
    assert len(caplog.records) == 2


def test_a_renamed_album_is_not_reported_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = UnreadableLog()
    with caplog.at_level(
        logging.ERROR, logger="punt_vox.daemon.programs.unreadable_log"
    ):
        log.report(_album("a1", "jazz-a1"), "bad json")
        log.report(_album("a1", "renamed-a1"), "bad json")
    assert len(caplog.records) == 1


def test_a_renamed_album_clears_under_its_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    log = UnreadableLog()
    with caplog.at_level(
        logging.ERROR, logger="punt_vox.daemon.programs.unreadable_log"
    ):
        log.report(_album("a1", "jazz-a1"), "bad json")
        log.clear(_album("a1", "album-a1"))
        log.report(_album("a1", "renamed-a1"), "bad json")
    assert len(caplog.records) == 2


def test_clear_of_an_unknown_album_is_harmless() -> None:
    UnreadableLog().clear(_album("never-seen", "x"))
