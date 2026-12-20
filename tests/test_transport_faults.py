"""Tests for punt_vox.daemon.providers.transport_faults: transport failure kinds."""

from __future__ import annotations

import logging
import ssl

import httpx
import httpx2
import pytest

from punt_vox.core.types.caller_errors import CaBundleError, ProviderConfigError
from punt_vox.daemon.providers.provider_faults import (
    ProviderTransportError,
    UnsendableHeaderError,
)
from punt_vox.daemon.providers.transport_faults import TransportFaults

_PATH = "/etc/private/host-ca.pem"


class _SdkConnectionError(Exception):
    """An SDK's own wrapper -- the shape openai.APIConnectionError has."""


def _wrapped(cause: BaseException, message: str = "Connection error.") -> Exception:
    """Return *cause* wrapped by an SDK error, linked the way ``raise from`` links."""
    wrapper = _SdkConnectionError(message)
    wrapper.__cause__ = cause
    return wrapper


def _chained(depth: int) -> httpx.ConnectError:
    """Return an httpx error with a verify failure *depth* links down its chain."""
    root: BaseException = ssl.SSLCertVerificationError(1, "verify failed")
    for _ in range(depth - 1):
        link = httpx.ConnectError("httpcore")
        link.__cause__ = root
        root = link
    top = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]")
    top.__cause__ = root
    return top


@pytest.fixture
def bundle_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", _PATH)


@pytest.fixture
def bundle_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)


class TestVerifyFailure:
    """A certificate the trust anchors reject is configuration: permanent."""

    @pytest.mark.usefixtures("bundle_set")
    @pytest.mark.parametrize("depth", [1, 2, 3])
    def test_with_bundle_set_names_ssl_cert_file(self, depth: int) -> None:
        translated = TransportFaults(_chained(depth)).translate()

        assert isinstance(translated, CaBundleError)
        assert "SSL_CERT_FILE" in str(translated)
        assert _PATH not in str(translated)

    @pytest.mark.usefixtures("bundle_set")
    def test_found_through_implicit_context(self) -> None:
        """An SDK that re-raises inside ``except`` links by ``__context__``."""
        top = httpx.ConnectError("wrapped")
        top.__context__ = ssl.SSLCertVerificationError(1, "verify failed")

        assert isinstance(TransportFaults(top).translate(), CaBundleError)

    @pytest.mark.usefixtures("bundle_unset")
    def test_without_bundle_is_still_permanent(self) -> None:
        """No SSL_CERT_FILE: the default bundle failed, and a retry fails the same."""
        translated = TransportFaults(_chained(2)).translate()

        assert isinstance(translated, CaBundleError)
        assert not isinstance(translated, ConnectionError)

    @pytest.mark.usefixtures("bundle_unset")
    def test_without_bundle_names_the_default_bundle(self) -> None:
        assert "default CA bundle" in str(TransportFaults(_chained(2)).translate())

    def test_with_only_ssl_cert_dir_names_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("SSL_CERT_FILE", raising=False)
        monkeypatch.setenv("SSL_CERT_DIR", "/etc/private/certs")

        assert "SSL_CERT_DIR" in str(TransportFaults(_chained(2)).translate())

    @pytest.mark.usefixtures("bundle_unset")
    def test_found_beneath_an_sdk_wrapper(self) -> None:
        """OpenAI wraps httpx's error in its own; the verify failure is below both."""
        translated = TransportFaults(_wrapped(_chained(2))).translate()

        assert isinstance(translated, CaBundleError)

    @pytest.mark.usefixtures("bundle_unset")
    def test_httpx_failure_names_certifi(self) -> None:
        """The ElevenLabs SDK's httpx falls back to certifi's bundle."""
        message = str(TransportFaults(_chained(2)).translate())

        assert "(certifi)" in message

    @pytest.mark.usefixtures("bundle_unset")
    def test_httpx2_failure_names_the_system_trust_store(self) -> None:
        """The OpenAI SDK's httpx2 falls back to the system store (truststore)."""
        connect = httpx2.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]")
        connect.__cause__ = ssl.SSLCertVerificationError(1, "verify failed")

        message = str(TransportFaults(_wrapped(connect)).translate())

        assert "system trust store" in message
        assert "(certifi)" not in message


class TestConfigurationFault:
    """A request httpx refuses to send is configuration, not the network."""

    # httpx's and httpx2's: the ElevenLabs SDK rides on the first, OpenAI's on
    # the fork, and the two packages' error classes are unrelated types.
    _FAULTS = (
        httpx.UnsupportedProtocol("Request URL has an unsupported protocol 'ftp://'"),
        httpx.ProxyError("407 Proxy Authentication Required"),
        httpx.LocalProtocolError("Illegal header value b'key\\n'"),
        httpx2.UnsupportedProtocol("Request URL has an unsupported protocol 'ftp'"),
        httpx2.ProxyError("407 Proxy Authentication Required"),
        httpx2.LocalProtocolError("Illegal header value b'key\\n'"),
    )
    _IDS = (
        "unsupported-protocol",
        "proxy",
        "local-protocol",
        "httpx2-unsupported-protocol",
        "httpx2-proxy",
        "httpx2-local-protocol",
    )

    @pytest.mark.usefixtures("bundle_unset")
    @pytest.mark.parametrize("fault", _FAULTS, ids=_IDS)
    def test_is_a_permanent_config_error(
        self, fault: httpx.RequestError | httpx2.RequestError
    ) -> None:
        translated = TransportFaults(fault).translate()

        assert isinstance(translated, ProviderConfigError)
        assert not isinstance(translated, ConnectionError)

    @pytest.mark.usefixtures("bundle_unset")
    @pytest.mark.parametrize("fault", _FAULTS, ids=_IDS)
    def test_found_beneath_an_sdk_wrapper(
        self, fault: httpx.RequestError | httpx2.RequestError
    ) -> None:
        assert isinstance(
            TransportFaults(_wrapped(fault)).translate(), ProviderConfigError
        )

    @pytest.mark.usefixtures("bundle_unset")
    def test_message_names_the_fault_type_not_its_text(self) -> None:
        """A URL can carry credentials; the message crosses the wire."""
        fault = httpx.UnsupportedProtocol("unsupported 'ftp://user:s3cret@host/'")

        message = str(TransportFaults(fault).translate())

        assert "UnsupportedProtocol" in message
        assert "s3cret" not in message


class TestTransientFailure:
    """Everything else is the network, and a retry may succeed."""

    @pytest.mark.usefixtures("bundle_set")
    def test_plain_connect_error_is_transient_even_with_bundle_set(self) -> None:
        translated = TransportFaults(httpx.ConnectError("refused")).translate()

        assert isinstance(translated, ProviderTransportError)
        assert "refused" in str(translated)

    @pytest.mark.usefixtures("bundle_unset")
    def test_is_a_connection_error(self) -> None:
        """Callers already treating OSError as transient need no new case."""
        assert isinstance(
            TransportFaults(httpx.ReadTimeout("slow")).translate(), ConnectionError
        )

    @pytest.mark.usefixtures("bundle_set")
    def test_cyclic_chain_terminates(self) -> None:
        first = httpx.ConnectError("a")
        second = httpx.ConnectError("b")
        first.__cause__ = second
        second.__cause__ = first

        assert isinstance(TransportFaults(first).translate(), ProviderTransportError)

    @pytest.mark.usefixtures("bundle_unset")
    def test_message_points_at_the_network(self) -> None:
        assert "check the network" in str(
            TransportFaults(httpx.ConnectError("refused")).translate()
        )

    @pytest.mark.usefixtures("bundle_unset")
    def test_message_names_the_innermost_cause_not_the_wrapper(self) -> None:
        """The SDK's "Connection error." says nothing; the refused socket does."""
        connect = httpx.ConnectError("httpx wrapper text")
        connect.__context__ = ConnectionRefusedError(111, "Connection refused")

        message = str(TransportFaults(_wrapped(connect)).translate())

        assert "ConnectionRefusedError" in message
        assert "Connection refused" in message
        assert "Connection error." not in message


class TestProxyFault:
    """A proxy that refuses credentials is configuration; one that fails is not.

    The texts are httpcore's own: an HTTP proxy's CONNECT reply is
    ``"<status> <reason>"``, a SOCKS proxy's refusals are fixed sentences.
    """

    _REFUSED = (
        "407 Proxy Authentication Required",
        "403 Forbidden",
        "Invalid username/password",
        (
            "Requested NO AUTHENTICATION REQUIRED from proxy server, but got "
            "USERNAME/PASSWORD."
        ),
    )
    _FAILING = (
        "503 Service Unavailable",
        "502 Bad Gateway",
        "Proxy Server could not connect: 5.",
    )

    @pytest.mark.usefixtures("bundle_unset")
    @pytest.mark.parametrize("text", _REFUSED)
    @pytest.mark.parametrize("kind", [httpx.ProxyError, httpx2.ProxyError])
    def test_credential_refusal_is_permanent(
        self, kind: type[httpx.ProxyError | httpx2.ProxyError], text: str
    ) -> None:
        translated = TransportFaults(_wrapped(kind(text))).translate()

        assert isinstance(translated, ProviderConfigError)
        assert "HTTPS_PROXY" in str(translated)

    @pytest.mark.usefixtures("bundle_unset")
    @pytest.mark.parametrize("text", _FAILING)
    @pytest.mark.parametrize("kind", [httpx.ProxyError, httpx2.ProxyError])
    def test_proxy_failure_is_transient(
        self, kind: type[httpx.ProxyError | httpx2.ProxyError], text: str
    ) -> None:
        translated = TransportFaults(_wrapped(kind(text))).translate()

        assert isinstance(translated, ProviderTransportError)
        assert text in str(translated)

    @pytest.mark.usefixtures("bundle_unset")
    def test_transient_proxy_message_points_at_the_proxy(self) -> None:
        """Not "check the network": the network to the proxy worked."""
        message = str(TransportFaults(httpx.ProxyError("503 Unavailable")).translate())

        assert "proxy" in message
        assert "HTTPS_PROXY" in message

    @pytest.mark.usefixtures("bundle_unset")
    def test_httpcore_link_beneath_httpx_is_classified_once(self) -> None:
        """httpx re-raises httpcore's ProxyError; the inner text is the same."""
        outer = httpx.ProxyError("503 Service Unavailable")
        outer.__cause__ = Exception("503 Service Unavailable")

        assert isinstance(TransportFaults(outer).translate(), ProviderTransportError)


class TestHeaderFault:
    """A header httpx will not send quotes its value -- the API key."""

    _KEY = "SECRETKEY123"

    def _fault(
        self, kind: type[httpx.LocalProtocolError | httpx2.LocalProtocolError]
    ) -> Exception:
        return _wrapped(kind(f"Illegal header value b'Bearer {self._KEY}\\n'"))

    @pytest.mark.parametrize(
        "kind", [httpx.LocalProtocolError, httpx2.LocalProtocolError]
    )
    def test_is_permanent_and_names_the_api_key(
        self, kind: type[httpx.LocalProtocolError | httpx2.LocalProtocolError]
    ) -> None:
        translated = TransportFaults(self._fault(kind)).translate()

        assert isinstance(translated, UnsendableHeaderError)
        assert isinstance(translated, ProviderConfigError)
        assert "stray whitespace or newlines" in str(translated)

    @pytest.mark.parametrize(
        "kind", [httpx.LocalProtocolError, httpx2.LocalProtocolError]
    )
    def test_never_logs_the_header_value(
        self,
        kind: type[httpx.LocalProtocolError | httpx2.LocalProtocolError],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        with caplog.at_level(logging.DEBUG):
            translated = TransportFaults(self._fault(kind)).translate()

        assert caplog.records
        assert all(self._KEY not in r.getMessage() for r in caplog.records)
        assert all(r.exc_info is None for r in caplog.records)
        assert self._KEY not in str(translated)
