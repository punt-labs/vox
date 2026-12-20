"""How a call reaches its agent: the opener always gets the call's own trace."""

from __future__ import annotations

import io
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, cast

from punt_vox.daemon.voice_agent.contracts import SessionOptions
from punt_vox.daemon.voice_agent.trace import EventTrace
from punt_vox.daemon.voice_call.agent_link import AgentLink
from punt_vox.daemon.voice_call.handoff_tool import HandoffTool

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from punt_vox.daemon.voice_call.agent_link import Opener


async def test_open_passes_the_url_options_and_the_links_own_trace() -> None:
    seen: list[tuple[str, SessionOptions, EventTrace]] = []

    @asynccontextmanager
    async def opener(
        url: str, options: SessionOptions, *, trace: EventTrace
    ) -> AsyncGenerator[str]:
        seen.append((url, options, trace))
        yield "conversation"

    trace = EventTrace(io.StringIO())
    options = SessionOptions("prompt", ())
    link = AgentLink(cast("Opener", opener), trace, HandoffTool(None))

    async with link.open("ws://peer", options) as conversation:
        assert cast("object", conversation) == "conversation"

    assert seen == [("ws://peer", options, trace)]


def test_an_unbriefed_link_keeps_the_opener_and_trace_and_takes_no_notes() -> None:
    trace = EventTrace(io.StringIO())
    opener = cast("Opener", object())

    link = AgentLink.for_handoff(opener, trace, None)

    assert link.opener is opener
    assert link.trace is trace
    assert link.notes.wire() is None
