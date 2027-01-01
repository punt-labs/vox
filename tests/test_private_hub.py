"""Tests for ``PrivateHub``: what a test is told when its Hub does not do its part."""

from __future__ import annotations

from typing import TYPE_CHECKING

import _private_hub
import pytest
from _private_hub import PrivateHub

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.subprocess

_CANNOT_SERVE = """
import runpy
import uvicorn

async def serve(self, sockets=None):
    raise OSError("no port to serve on")

uvicorn.Server.serve = serve
runpy.run_path({program!r}, run_name="__main__")
"""


async def test_a_hub_that_cannot_serve_ends_with_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "broken_hub.py"
    broken.write_text(_CANNOT_SERVE.format(program=str(_private_hub._PROGRAM)))
    monkeypatch.setattr(_private_hub, "_PROGRAM", broken)
    with pytest.raises(AssertionError, match="the private Hub ended"):
        async with PrivateHub.running(monkeypatch):
            pass
    assert "no port to serve on" in capfd.readouterr().err


async def test_a_wait_that_ends_in_vain_shows_what_the_hub_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with PrivateHub.running(monkeypatch) as hub:
        monkeypatch.setattr(_private_hub, "_WITHIN_S", 0.2)
        with pytest.raises(AssertionError, match=r"HubView\(entries=\(\), rooms=\(\)"):
            await hub.until(lambda view: bool(view.rooms))
