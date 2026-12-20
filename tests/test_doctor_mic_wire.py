"""The doctor's microphone row, driven by a voxd error frame over a real socket.

Nothing between the frame and the row is patched: a websocket server on
loopback answers ``mic_probe`` with the frame voxd sends, and the doctor reads
it through the real transport, :class:`DaemonControl` and
:class:`MicCaptureCheck`. The ``incomplete_install`` flag is what turns the
row from a warning about the device into a failure naming the missing part.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

import pytest
from websockets.sync.server import serve

from punt_vox.setup.doctor_call_daemon import MicCaptureCheck

if TYPE_CHECKING:
    from collections.abc import Iterator

    from websockets.sync.server import Server, ServerConnection

_MISSING = (
    "the vox install is incomplete: the PortAudio library is missing"
    " (libasound.so.2: cannot open shared object file); re-run install.sh"
)


class _ErrorDaemon:
    """Answer every request with an error frame carrying *extra* fields."""

    def __init__(self, extra: dict[str, object]) -> None:
        self.extra = extra
        self.requests: list[dict[str, object]] = []

    def handle(self, socket: ServerConnection) -> None:
        request = json.loads(socket.recv())
        self.requests.append(request)
        frame = {"type": "error", "message": _MISSING, **self.extra}
        socket.send(json.dumps({**frame, "id": request["id"]}))


@pytest.fixture
def daemon(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_ErrorDaemon]:
    fake = _ErrorDaemon(request.param)
    server: Server = serve(fake.handle, "127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("VOXD_HOST", "127.0.0.1")
    monkeypatch.setenv("VOXD_PORT", str(server.socket.getsockname()[1]))
    monkeypatch.setenv("VOXD_TOKEN", "test-token")
    try:
        yield fake
    finally:
        server.shutdown()
        thread.join(5)


@pytest.mark.parametrize("daemon", [{"incomplete_install": True}], indirect=True)
def test_an_incomplete_install_frame_fails_the_row(daemon: _ErrorDaemon) -> None:
    result = MicCaptureCheck().run()
    assert [r["type"] for r in daemon.requests] == ["mic_probe"]
    assert result.status_kind == "fail"
    assert result.message == f"Microphone (voxd): {_MISSING}"


@pytest.mark.parametrize("daemon", [{}], indirect=True)
def test_the_same_frame_without_the_flag_only_warns(daemon: _ErrorDaemon) -> None:
    result = MicCaptureCheck().run()
    assert result.status_kind == "warn"
