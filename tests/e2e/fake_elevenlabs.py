"""A stand-in for ElevenLabs music that a real daemon reaches through its proxy.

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
from threading import Thread
from typing import TYPE_CHECKING, Self, cast, final

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

__all__ = ["FakeElevenLabs"]

_HOST = "api.elevenlabs.io"
_KEY = "made-up-key-for-the-stand-in"
_MUSIC = "/v1/music/stream"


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

    fake: FakeElevenLabs  # Bound by the fake right after construction.

    def handle_error(self, request: object, client_address: object) -> None:
        del request, client_address
        self.fake.refused.append(f"handler failed: {traceback.format_exc().strip()}")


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
        self._refuse(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        in_tunnel = isinstance(self.connection, ssl.SSLSocket)
        if not in_tunnel or self.path.partition("?")[0] != _MUSIC:
            self._refuse(HTTPStatus.NOT_FOUND)
        elif self.headers.get("xi-api-key") != _KEY:
            self._refuse(HTTPStatus.UNAUTHORIZED)
        else:
            self._fake.music_requests.append(json.loads(body))
            self._reply(HTTPStatus.OK, "audio/mpeg", self._fake.mp3)

    def finish(self) -> None:
        super().finish()
        # The server closes the socket it accepted, not the TLS one around it.
        self.connection.close()

    def _refuse(self, status: HTTPStatus) -> None:
        self._fake.refused.append(f"{self.command} {self.path}: {status}")
        self._reply(status, "application/json", b'{"detail": "refused by the test"}')

    def _reply(self, status: HTTPStatus, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@final
class FakeElevenLabs:
    """Answer each music request with one MP3, and record what was asked.

    ``music_requests`` holds the JSON body of each request that got the MP3.
    ``refused`` names everything else that arrived.
    """

    __slots__ = (
        "_certificate",
        "_mp3",
        "_music_requests",
        "_refused",
        "_server",
        "_thread",
        "_tls",
    )
    _mp3: bytes
    _certificate: Path
    _tls: ssl.SSLContext
    _music_requests: list[dict[str, object]]
    _refused: list[str]
    _server: _Server
    _thread: Thread

    def __new__(cls, mp3: bytes, folder: Path) -> Self:
        """Serve ``mp3``; keep the throwaway certificate in ``folder``."""
        self = super().__new__(cls)
        self._mp3 = mp3
        self._certificate = folder / "elevenlabs.pem"
        _write_certificate(self._certificate)
        self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._tls.load_cert_chain(self._certificate)
        self._music_requests = []
        self._refused = []
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.fake = self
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
    def mp3(self) -> bytes:
        return self._mp3

    @property
    def tls(self) -> ssl.SSLContext:
        return self._tls

    @property
    def music_requests(self) -> list[dict[str, object]]:
        return self._music_requests

    @property
    def refused(self) -> list[str]:
        return self._refused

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
