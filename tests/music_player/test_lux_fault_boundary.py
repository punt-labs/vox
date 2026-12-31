"""Metadata-only boundary diagnostics preserve process-control exceptions."""

import asyncio
import linecache
import logging
import re

import pytest

from punt_vox.daemon.music_player import scene
from punt_vox.daemon.music_player.lux_fault_boundary import LuxFaultBoundary
from punt_vox.daemon.music_player.player_view import PlayerView
from punt_vox.daemon.music_player.window_look import WindowLook


def test_success_has_no_diagnostic(caplog: pytest.LogCaptureFixture) -> None:
    with LuxFaultBoundary(logging.getLogger(__name__), "operation failed") as fault:
        pass
    assert not fault.failed()
    assert not [r for r in caplog.records if r.name == __name__]


def test_fault_omits_exception_values(caplog: pytest.LogCaptureFixture) -> None:
    with LuxFaultBoundary(logging.getLogger(__name__), "operation failed") as fault:
        raise ValueError("private-value")
    assert fault.failed()
    [record] = [r for r in caplog.records if r.name == __name__]
    assert record.getMessage() == "[lux] operation failed (ValueError)"
    assert record.exc_info is None
    assert "private-value" not in caplog.text


def test_a_fault_raised_in_a_library_names_the_line_of_vox_that_called_it(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(**_: object) -> None:
        raise TypeError("private-value")

    monkeypatch.setattr(scene, "TextElement", refuse)
    with LuxFaultBoundary(logging.getLogger(__name__), "operation failed"):
        scene.AlbumListScene((), PlayerView.idle()).render_request(WindowLook())

    [record] = [r for r in caplog.records if r.name == __name__]
    place = re.fullmatch(
        r"\[lux\] operation failed \(TypeError at scene\.py:(\d+) in _status\)",
        record.getMessage(),
    )
    assert place is not None, record.getMessage()
    assert "TextElement(" in linecache.getline(scene.__file__, int(place[1]))
    assert "private-value" not in caplog.text


def test_cancellation_propagates_without_logging(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        pytest.raises(asyncio.CancelledError),
        LuxFaultBoundary(logging.getLogger(__name__), "operation failed"),
    ):
        raise asyncio.CancelledError
    assert not [r for r in caplog.records if r.name == __name__]


def test_a_repeated_fault_is_an_error_again_after_another_one_or_a_success(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    boundary = LuxFaultBoundary(logging.getLogger(__name__), "operation failed")
    for fault in ("first", "first", "second", None, "second"):
        with boundary:
            if fault is not None:
                raise ValueError(fault)
    levels = [r.levelno for r in caplog.records if r.name == __name__]
    assert levels == [logging.ERROR, logging.DEBUG, logging.ERROR, logging.ERROR]


def test_a_forgotten_fault_is_an_error_when_it_comes_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    boundary = LuxFaultBoundary(logging.getLogger(__name__), "operation failed")
    for _ in range(2):
        boundary.forget()
        with boundary:
            raise ValueError("first")
    levels = [r.levelno for r in caplog.records if r.name == __name__]
    assert levels == [logging.ERROR] * 2


def test_a_reused_boundary_reports_only_its_latest_operation() -> None:
    boundary = LuxFaultBoundary(logging.getLogger(__name__), "operation failed")
    with boundary:
        raise ValueError("first")
    with boundary:
        pass

    assert boundary.failed() is False
