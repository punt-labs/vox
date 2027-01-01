"""A stand-in for ElevenLabs that a real daemon reaches through its proxy.

The daemon is told to use this server as its HTTPS proxy and to trust its
certificate. The server ends the TLS connection itself and answers the request,
so nothing is ever sent on: every other host, path and key is refused.
"""

from __future__ import annotations

import datetime
import json
import ssl
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from typing import TYPE_CHECKING, Self, cast, final

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

__all__ = ["TONE_PITCHES", "TONE_SECONDS", "FakeElevenLabs"]

# The MP3s that the shared fixture answers with: their pitches in Hz, and the length.
TONE_PITCHES = (330, 550, 770)
TONE_SECONDS = 3.0

_HOST = "api.elevenlabs.io"
_KEY = "made-up-key-for-the-stand-in"
_MUSIC = "/v1/music/stream"
_HOLD_S = 60.0  # the longest that a held request waits
_VOICE_ID = "voice-of-the-stand-in"
_SPEECH = f"/v1/text-to-speech/{_VOICE_ID}/stream"
_VOICES = "/v1/voices"
# The daemon looks up its default voice by name before it speaks.
_VOICE_LIST = {"voices": [{"voice_id": _VOICE_ID, "name": "Matilda"}]}


def _write_certificate(path: Path) -> None:
    """Write a key and a one-day certificate for the ElevenLabs host to ``path``.

    It signs itself, so the one file is both what the server shows and what the
    daemon trusts.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, _HOST)])
    now = datetime.datetime.now(datetime.UTC)
    day = datetime.timedelta(days=1)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - day)
        .not_valid_after(now + day)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(_HOST)]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )


@final
class _Server(ThreadingHTTPServer):
    """Keep a handler's exception for the test instead of printing it."""

    _fake: FakeElevenLabs

    @property
    def fake(self) -> FakeElevenLabs:
        return self._fake

    def answer_for(self, fake: FakeElevenLabs) -> None:
        """Take the answers from ``fake``; call it before the server runs.

        The constructor cannot take it: its arguments also reach the
        ``__init__`` of the standard library's server.
        """
        self._fake = fake

    def handle_error(self, request: object, client_address: object) -> None:
        del request, client_address
        self._fake.record_refusal(f"handler failed: {traceback.format_exc().strip()}")


class _Handler(BaseHTTPRequestHandler):
    """Open the tunnel to ElevenLabs, then answer the request that comes through."""

    @property
    def _fake(self) -> FakeElevenLabs:
        return cast("_Server", self.server).fake

    def do_CONNECT(self) -> None:
        if self.path != f"{_HOST}:443":
            self._refuse(HTTPStatus.FORBIDDEN)
            return
        self.send_response(HTTPStatus.OK)
        self.end_headers()
        self.connection = self._fake.tls.wrap_socket(self.connection, server_side=True)
        self.rfile = self.connection.makefile("rb")
        self.wfile = self.connection.makefile("wb")
        # Read the next request, which is the one inside the tunnel.
        self.close_connection = False

    def do_GET(self) -> None:
        if self._admitted(_VOICES):
            self._reply(
                HTTPStatus.OK, "application/json", json.dumps(_VOICE_LIST).encode()
            )

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if not self._admitted(_MUSIC, _SPEECH):
            return
        if self._route == _MUSIC:
            mp3 = self._fake.answer_music(json.loads(body))
        else:
            mp3 = self._fake.answer_speech(json.loads(body))
        self._reply(HTTPStatus.OK, "audio/mpeg", mp3)

    @property
    def _route(self) -> str:
        """The path without its query."""
        return self.path.partition("?")[0]

    def _admitted(self, *routes: str) -> bool:
        """Return whether the request may be answered; refuse it if not."""
        in_tunnel = isinstance(self.connection, ssl.SSLSocket)
        if not in_tunnel or self._route not in routes:
            self._refuse(HTTPStatus.NOT_FOUND)
            return False
        if self.headers.get("xi-api-key") != _KEY:
            self._refuse(HTTPStatus.UNAUTHORIZED)
            return False
        return True

    def send_error(
        self,
        code: int,
        message: str | None = None,  # None: the standard text for the code.
        explain: str | None = None,  # None: the standard text for the code.
    ) -> None:
        """Record what the standard library refuses: other methods, broken requests.

        A broken request may have no method or path, so its whole first line is
        recorded. That is empty when the line was too long to read.
        """
        self._fake.record_refusal(f"{self.requestline or '(no request line)'}: {code}")
        super().send_error(code, message, explain)

    def finish(self) -> None:
        super().finish()
        # The server closes only the plain socket it accepted. The TLS socket that
        # do_CONNECT made is known only here, so it must be closed here.
        self.connection.close()

    def _refuse(self, status: HTTPStatus) -> None:
        self._fake.record_refusal(f"{self.command} {self.path}: {status}")
        self._reply(status, "application/json", b'{"detail": "refused by the test"}')

    def _reply(self, status: HTTPStatus, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@final
class FakeElevenLabs:
    """Answer each music or speech request with an MP3, and record what was asked.

    The first request of each kind gets the first MP3, the second gets the second,
    and so on, starting again after the last.
    ``music_requests`` and ``speech_requests`` hold the JSON body of each request
    that got an MP3. A request for the list of voices is answered and not kept.
    ``refused`` names everything else that arrived.
    """

    __slots__ = (
        "_certificate",
        "_held",
        "_mp3s",
        "_music_requests",
        "_refused",
        "_server",
        "_speech_requests",
        "_thread",
        "_tls",
    )
    _mp3s: tuple[bytes, ...]
    _certificate: Path
    _held: dict[str, Event]
    _tls: ssl.SSLContext
    _music_requests: list[dict[str, object]]
    _speech_requests: list[dict[str, object]]
    _refused: list[str]
    _server: _Server
    _thread: Thread

    def __new__(cls, mp3s: tuple[bytes, ...], folder: Path) -> Self:
        """Serve ``mp3s``; keep the throwaway certificate in ``folder``."""
        self = super().__new__(cls)
        self._mp3s = mp3s
        self._certificate = folder / "elevenlabs.pem"
        self._held = {}
        _write_certificate(self._certificate)
        self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._tls.load_cert_chain(self._certificate)
        self._music_requests = []
        self._speech_requests = []
        self._refused = []
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.answer_for(self)
        self._thread = Thread(target=self._server.serve_forever, daemon=True)
        return self

    @property
    def env(self) -> dict[str, str]:
        """The variables that send a daemon's ElevenLabs requests here."""
        return {
            "ELEVENLABS_API_KEY": _KEY,
            "HTTPS_PROXY": f"http://127.0.0.1:{self._server.server_address[1]}",
            "SSL_CERT_FILE": str(self._certificate),
        }

    @property
    def tls(self) -> ssl.SSLContext:
        return self._tls

    @property
    def music_requests(self) -> list[dict[str, object]]:
        return self._music_requests

    @property
    def speech_requests(self) -> list[dict[str, object]]:
        return self._speech_requests

    @property
    def refused(self) -> list[str]:
        return self._refused

    def answer_music(self, body: dict[str, object]) -> bytes:
        """Keep the JSON body of a music request, and return its MP3.

        A request that is held gets it once its event is set.
        """
        mp3 = self._answer(self._music_requests, body)
        for words, released in self._held.items():
            if words in str(body["prompt"]):
                released.wait(_HOLD_S)
        return mp3

    def hold(self, words: str) -> Event:
        """Hold each music request with ``words`` in its prompt until the event is set.

        Call it before the request is made.
        """
        return self._held.setdefault(words, Event())

    def answer_speech(self, body: dict[str, object]) -> bytes:
        """Keep the JSON body of a speech request, and return its MP3."""
        return self._answer(self._speech_requests, body)

    def _answer(
        self, requests: list[dict[str, object]], body: dict[str, object]
    ) -> bytes:
        requests.append(body)
        return self._mp3s[(len(requests) - 1) % len(self._mp3s)]

    def record_refusal(self, what: str) -> None:
        """Keep one thing that arrived and did not get an MP3."""
        self._refused.append(what)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,  # Context-manager protocol shape.
        exc: BaseException | None,  # Context-manager protocol shape.
        tb: TracebackType | None,  # Context-manager protocol shape.
    ) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
