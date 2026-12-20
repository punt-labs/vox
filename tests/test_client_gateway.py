"""Tests for the gateway layer: control DTOs and the client-backed adapter.

The DTOs (:mod:`punt_vox.program_control`) are pure value objects; the adapter
(:class:`ClientProgramGateway`) is a thin verb-adapter that runs each call as
the matching ``ProgramClient`` coroutine and returns the typed value it parsed.
Tested through a driver that runs each operation on a mocked ``ProgramClient``,
so no daemon is needed. Wire parsing itself is tested in ``test_client.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

from punt_vox.client.driver import SyncDriver
from punt_vox.client.gateway import ClientProgramGateway
from punt_vox.core.types.programs import Mode, ProgramStatus
from punt_vox.core.types.programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
    StartRequest,
)
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.core.types.programs.status_views import NowPlaying

if TYPE_CHECKING:
    import pytest

# ---------------------------------------------------------------------------
# Control DTOs
# ---------------------------------------------------------------------------


def test_command_outcome_applied_and_rejected() -> None:
    """ok/rejected build the two F7 results with the right applied flag."""
    assert CommandOutcome.ok("on") == CommandOutcome(applied=True, message="on")
    assert CommandOutcome.rejected("lost race").applied is False


def test_start_request_defaults_to_no_prompts() -> None:
    """An empty StartRequest carries no authoring; the daemon refuses to create."""
    request = StartRequest()

    assert request.style is None
    assert request.name is None
    assert request.prompts is None


def test_program_summary_display_line() -> None:
    """A summary renders the handle, id, ready/total counts, and format label."""
    summary = ProgramSummary(
        id="a3f1c9", style="trance", vibe="calm", format="music", ready=5, total=12
    )

    line = summary.display_line()

    assert "trance--calm" in line
    assert "a3f1c9" in line
    assert "5/12" in line
    assert "music" in line


# ---------------------------------------------------------------------------
# ClientProgramGateway -- verb to ProgramClient coroutine
# ---------------------------------------------------------------------------


def _gateway(programs: AsyncMock) -> ClientProgramGateway:
    """Return a gateway whose every connection runs on *programs*."""

    # Any: the operation returns whatever the mocked coroutine was given.
    def drive(
        op: Callable[[MagicMock], Coroutine[Any, Any, Any]], **_kw: object
    ) -> Any:
        with patch("punt_vox.client.gateway.ProgramClient", return_value=programs):
            return asyncio.run(op(MagicMock()))

    driver = MagicMock(spec=SyncDriver)
    driver.drive.side_effect = drive
    return ClientProgramGateway(driver)


def test_status_returns_the_parsed_status() -> None:
    """status() returns the typed ProgramStatus the client already parsed."""
    parsed = ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(1, 12))
    programs = AsyncMock()
    programs.status.return_value = parsed

    status = _gateway(programs).status()

    programs.status.assert_awaited_once_with()
    assert status is parsed
    assert status.mode is Mode.PLAYING


def test_start_forwards_the_request_and_returns_the_outcome() -> None:
    """start() forwards the authored request and returns the client's outcome."""
    programs = AsyncMock()
    programs.start.return_value = CommandOutcome.ok("on")
    request = StartRequest(style="techno")

    outcome = _gateway(programs).start(request)

    programs.start.assert_awaited_once_with(request)
    assert outcome == CommandOutcome(applied=True, message="on")


def test_advance_returns_the_client_outcome() -> None:
    """advance() returns the rejection the client read."""
    programs = AsyncMock()
    programs.advance.return_value = CommandOutcome.rejected("lost race")

    outcome = _gateway(programs).advance()

    programs.advance.assert_awaited_once_with()
    assert (outcome.applied, outcome.message) == (False, "lost race")


def test_each_transport_verb_runs_its_own_coroutine() -> None:
    """stop, prev, pause and resume each reach the matching coroutine."""
    programs = AsyncMock()
    for verb in ("stop", "prev", "pause", "resume"):
        getattr(programs, verb).return_value = CommandOutcome.ok(verb)
    gateway = _gateway(programs)

    outcomes = (gateway.stop(), gateway.prev(), gateway.pause(), gateway.resume())

    assert [o.message for o in outcomes] == ["stop", "prev", "pause", "resume"]
    for verb in ("stop", "prev", "pause", "resume"):
        getattr(programs, verb).assert_awaited_once_with()


def test_command_outcome_display_prefers_reason_over_default() -> None:
    """display() shows the daemon reason when present, the default when silent."""
    assert CommandOutcome.rejected("no track").display("Playing.") == "no track"
    assert CommandOutcome.ok("").display("Playing.") == "Playing."
    assert CommandOutcome.ok("live line").display("Playing.") == "live line"


def test_select_forwards_the_request() -> None:
    """select() forwards the selection request unchanged."""
    programs = AsyncMock()
    programs.select.return_value = CommandOutcome.ok("ok")
    request = SelectionRequest(style="trance", vibe="calm")

    _gateway(programs).select(request)

    programs.select.assert_awaited_once_with(request)


def test_catalog_returns_the_client_summaries() -> None:
    """catalog() returns the typed summaries the client parsed."""
    summaries = (
        ProgramSummary(
            id="a3f1c9",
            style="trance",
            vibe="calm",
            format="music",
            ready=5,
            total=12,
            name="mix",
        ),
        ProgramSummary(
            id="7b2e04", style="lofi", vibe="focus", format="music", ready=1
        ),
    )
    programs = AsyncMock()
    programs.catalog.return_value = summaries

    catalog = _gateway(programs).catalog()

    programs.catalog.assert_awaited_once_with()
    assert catalog == summaries


def test_to_daemon_dials_the_environment_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """to_daemon() opens its connection to the daemon VOXD_HOST names."""
    monkeypatch.setenv("VOXD_HOST", "10.0.0.9")
    programs = AsyncMock()
    programs.status.return_value = ProgramStatus.idle()
    with (
        patch("punt_vox.client.driver.VoxClient", return_value=AsyncMock()) as made,
        patch("punt_vox.client.gateway.ProgramClient", return_value=programs),
    ):
        status = ClientProgramGateway.to_daemon().status()

    made.assert_called_once_with(host="10.0.0.9", port=None, token=None)
    assert status == ProgramStatus.idle()
