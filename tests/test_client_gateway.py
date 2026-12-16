"""Tests for the gateway layer: control DTOs and the client-backed adapter.

The DTOs (:mod:`punt_vox.program_control`) are pure value objects; the adapter
(:class:`ClientProgramGateway`) is a thin verb-adapter that drives each call as
the matching ``program_*`` coroutine of a ``VoxClient`` and returns the typed
value the client already parsed. Tested through a driver that runs each
operation on a mocked async client, so no daemon is needed. Wire parsing itself
lives on the client (``test_client.py``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

from punt_vox.client_driver import SyncDriver
from punt_vox.client_gateway import ClientProgramGateway
from punt_vox.types_programs import Mode, ProgramStatus
from punt_vox.types_programs.control import (
    CommandOutcome,
    ProgramSummary,
    SelectionRequest,
    StartRequest,
)
from punt_vox.types_programs.identifiers import ProgramName
from punt_vox.types_programs.status_views import NowPlaying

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
# ClientProgramGateway -- wire translation
# ---------------------------------------------------------------------------


def _gateway(client: AsyncMock) -> ClientProgramGateway:
    """Return a gateway whose driver runs every operation on *client*."""

    # Any: the operation returns whatever the mocked coroutine was given.
    def drive(
        op: Callable[[AsyncMock], Coroutine[Any, Any, Any]], **_kw: object
    ) -> Any:
        return asyncio.run(op(client))

    driver = MagicMock(spec=SyncDriver)
    driver.drive.side_effect = drive
    return ClientProgramGateway(driver)


def test_status_delegates_and_returns_the_client_status() -> None:
    """status() returns the typed ProgramStatus the client already parsed."""
    parsed = ProgramStatus.radio(ProgramName("ambient_techno"), NowPlaying(1, 12))
    client = AsyncMock()
    client.program_status.return_value = parsed

    status = _gateway(client).status()

    client.program_status.assert_awaited_once_with()
    assert status is parsed
    assert status.mode is Mode.PLAYING


def test_start_forwards_request_and_returns_the_outcome() -> None:
    """start() forwards the authored request and returns the client's outcome."""
    client = AsyncMock()
    client.program_on.return_value = CommandOutcome.ok("on")

    outcome = _gateway(client).start(StartRequest(style="techno"))

    client.program_on.assert_awaited_once_with(
        style="techno", vibe=None, name=None, prompts=None
    )
    assert outcome == CommandOutcome(applied=True, message="on")


def test_advance_returns_the_client_outcome() -> None:
    """advance() delegates to program_next and returns its CommandOutcome."""
    client = AsyncMock()
    client.program_next.return_value = CommandOutcome.rejected("lost race")

    outcome = _gateway(client).advance()

    client.program_next.assert_awaited_once_with()
    assert outcome.applied is False
    assert outcome.message == "lost race"


def test_stop_delegates_to_program_stop() -> None:
    """stop() delegates to program_stop and returns its outcome."""
    client = AsyncMock()
    client.program_stop.return_value = CommandOutcome.ok("")

    outcome = _gateway(client).stop()

    client.program_stop.assert_awaited_once_with()
    assert outcome.applied is True


def test_command_outcome_display_prefers_reason_over_default() -> None:
    """display() shows the daemon reason when present, the default when silent."""
    assert CommandOutcome.rejected("no track").display("Playing.") == "no track"
    assert CommandOutcome.ok("").display("Playing.") == "Playing."
    assert CommandOutcome.ok("live line").display("Playing.") == "live line"


def test_select_by_tags_forwards_the_query() -> None:
    """select() forwards the tag query (style/vibe/name) to the wire."""
    client = AsyncMock()
    client.program_select.return_value = CommandOutcome.ok("ok")

    _gateway(client).select(SelectionRequest(style="trance", vibe="calm"))

    client.program_select.assert_awaited_once_with(
        style="trance", vibe="calm", name=None, album_id=None
    )


def test_select_by_id_forwards_the_album_id() -> None:
    """select() forwards an exact album id as a direct lookup."""
    client = AsyncMock()
    client.program_select.return_value = CommandOutcome.ok("ok")

    _gateway(client).select(SelectionRequest(id="a3f1c9"))

    client.program_select.assert_awaited_once_with(
        style=None, vibe=None, name=None, album_id="a3f1c9"
    )


def test_catalog_returns_the_client_summaries() -> None:
    """catalog() delegates to program_list and returns its typed summaries."""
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
    client = AsyncMock()
    client.program_list.return_value = summaries

    catalog = _gateway(client).catalog()

    client.program_list.assert_awaited_once_with()
    assert catalog == summaries


def test_to_daemon_dials_the_environment_daemon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """to_daemon() reaches the daemon the VOXD_* environment names."""
    monkeypatch.setenv("VOXD_HOST", "10.0.0.9")
    client = AsyncMock()
    client.program_status.return_value = ProgramStatus.idle()
    with patch("punt_vox.client_driver.VoxClient", return_value=client) as made:
        status = ClientProgramGateway.to_daemon().status()

    made.assert_called_once_with(host="10.0.0.9", port=None, token=None)
    assert status == ProgramStatus.idle()
