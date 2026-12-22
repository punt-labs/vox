"""Tests for punt_vox.daemon.record_handler -- daemon-side store writes."""
# pyright: reportPrivateUsage=false

from __future__ import annotations

import asyncio
import errno
import logging
import os
import threading
from pathlib import Path
from typing import Self
from unittest.mock import AsyncMock, MagicMock

import pytest
from _speech_defaults import held_defaults
from _voice_catalogue import FakeCatalogue
from starlette.websockets import WebSocketDisconnect

from punt_vox.core.types.caller_errors import CaBundleError
from punt_vox.core.types.provider_errors import ProviderAuthError, UnknownProviderError
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.daemon import quip_cache as cache
from punt_vox.daemon.outcome_discard import OutcomeDiscard
from punt_vox.daemon.output_discard import OutputDiscard
from punt_vox.daemon.record_handler import RecordHandler
from punt_vox.daemon.record_store import RecordStore, RecordWrite
from punt_vox.daemon.synthesis import SynthesisPipeline
from punt_vox.daemon.synthesis_backend import SynthesisBackend
from punt_vox.daemon.synthesis_result import SynthesisOutcome
from punt_vox.daemon.voice_selection.selector import VoiceSelector
from punt_vox.daemon.voice_selection.store import SelectionStore


def _handler(
    store: RecordStore, source: Path, *, cached: bool = False
) -> RecordHandler:
    """Build a RecordHandler whose synthesis lands *source* (no real TTS)."""
    synth = MagicMock()
    synth.synthesize_to_file = AsyncMock(
        return_value=SynthesisOutcome(path=source, cached=cached)
    )
    return RecordHandler(synthesis=synth, store=store, defaults=held_defaults())


def _store(tmp_path: Path) -> RecordStore:
    return RecordStore(tmp_path / "recordings")


class OverlongNameProbe:
    """Find the shortest multibyte name a directory's filesystem refuses.

    ``PC_NAME_MAX`` is 255 on both ext4 and APFS, but ext4 counts bytes and
    APFS counts characters, so a name of 128 two-byte characters overflows
    the one and is legal on the other. Ask the filesystem rather than assume,
    and refuse to guess: a candidate is returned only once the filesystem has
    actually rejected it with ``ENAMETOOLONG``.
    """

    _CHAR = "\u00e9"
    _directory: Path
    _limit: int

    def __new__(cls, directory: Path) -> Self:
        self = super().__new__(cls)
        self._directory = directory
        self._limit = os.pathconf(directory, "PC_NAME_MAX")
        return self

    def shortest(self) -> str:
        """Return the first candidate the filesystem refuses, or raise."""
        for candidate in self._candidates():
            if self._is_refused(candidate):
                return candidate
        msg = (
            f"{self._directory} accepted every overlong name probed "
            f"(PC_NAME_MAX={self._limit}); the too-long test cannot run here"
        )
        raise RuntimeError(msg)

    def _candidates(self) -> tuple[str, str]:
        by_bytes = self._CHAR * (self._limit // len(os.fsencode(self._CHAR)) + 1)
        by_chars = self._CHAR * (self._limit + 1)
        return by_bytes, by_chars

    def _is_refused(self, name: str) -> bool:
        path = self._directory / name
        try:
            path.touch()
        except OSError as exc:
            if exc.errno != errno.ENAMETOOLONG:
                raise
            return True
        path.unlink()
        return False


class TestOverlongNameProbe:
    def test_raises_when_the_filesystem_refuses_neither_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A probe that finds no refused name must fail loudly, not guess."""

        def accept(path: Path, mode: int = 0o666, exist_ok: bool = True) -> None:
            """Stand in for touch and unlink on a filesystem that refuses nothing."""

        monkeypatch.setattr(Path, "touch", accept)
        monkeypatch.setattr(Path, "unlink", accept)
        with pytest.raises(RuntimeError, match="accepted every overlong name"):
            OverlongNameProbe(tmp_path).shortest()


def _capturing_ws() -> tuple[MagicMock, list[dict[str, object]]]:
    """Return a mock websocket and the list of payloads it is sent."""
    sent: list[dict[str, object]] = []

    async def _send(payload: dict[str, object]) -> None:
        sent.append(payload)

    ws = MagicMock()
    ws.send_json = AsyncMock(side_effect=_send)
    return ws, sent


@pytest.mark.parametrize("write_fails", [False, True])
async def test_cache_hit_record_survives_eviction_during_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    *,
    write_fails: bool,
) -> None:
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(cache, "MAX_ENTRIES", 1)
    source = tmp_path / "source.mp3"
    source.write_bytes(b"audio")
    cached = cache.CacheKey("hello", SynthesisSpec(provider="elevenlabs")).store(source)
    assert cached is not None
    store = _store(tmp_path)
    loop = asyncio.get_running_loop()
    started: asyncio.Future[Path] = loop.create_future()
    resume = threading.Event()
    place = RecordStore.place
    discarded = asyncio.Event()
    discard = OutcomeDiscard.now

    def delayed_place(
        self: RecordStore, *, source: Path, text: str, name: str | None
    ) -> RecordWrite:
        loop.call_soon_threadsafe(started.set_result, source)
        if not resume.wait(timeout=5):
            raise TimeoutError("recording did not resume")
        if write_fails:
            raise OSError("record store denied the write")
        return place(self, source=source, text=text, name=name)

    monkeypatch.setattr(RecordStore, "place", delayed_place)

    def mark_discarded(outcome_discard: OutcomeDiscard) -> None:
        discard(outcome_discard)
        discarded.set()

    monkeypatch.setattr(OutcomeDiscard, "now", mark_discarded)
    ws, sent = _capturing_ws()
    handler = RecordHandler(
        synthesis=SynthesisPipeline(
            backend=SynthesisBackend(),
            discards=OutputDiscard,
            playback_mutex=asyncio.Lock(),
        ),
        store=store,
        defaults=held_defaults(),
    )
    request = asyncio.create_task(
        handler(
            {
                "type": "record",
                "text": "hello",
                "provider": "elevenlabs",
                "name": "queued.mp3",
            },
            ws,
        )
    )
    try:
        snapshot = await asyncio.wait_for(started, timeout=2)
        os.utime(cached, (1, 1))
        assert cache.CacheKey("later", SynthesisSpec(provider="elevenlabs")).store(
            source
        )
        assert not cached.exists()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert snapshot.read_bytes() == b"audio"
    finally:
        resume.set()
        if not request.done():
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request

    await asyncio.wait_for(discarded.wait(), timeout=2)
    recording = store.root / "queued.mp3"
    if write_fails:
        assert not recording.exists()
        assert (
            "Abandoned recording write failed: OSError: record store denied"
            in caplog.text
        )
    else:
        assert recording.read_bytes() == b"audio"
        assert recording.stat().st_mode & 0o777 == 0o600
    assert not snapshot.exists()
    assert [frame["type"] for frame in sent] == ["recording"]


class TestRecordHandler:
    """The record handler stores the file daemon-side and returns its locator."""

    def test_long_record_delivers_byte_correct_file(self, tmp_path: Path) -> None:
        data = b"\xff\xfb\x90\x00" * 300_000  # ~1.2 MiB, over the old 1 MiB cap
        src = tmp_path / "src.mp3"
        src.write_bytes(data)
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": "hello"}
        asyncio.run(_handler(store, src)(msg, ws))

        assert sent[0]["type"] == "recording"  # ack precedes the file
        audio = next(p for p in sent if p["type"] == "audio")
        # The wire `path` is relativized (no absolute prefix); the file is located
        # by its bare name under the store root, not by reconstructing an abs path.
        assert not str(audio["path"]).startswith("/")
        landed = store.root / str(audio["name"])
        assert landed.parent == store.root  # contained in the store
        assert landed.read_bytes() == data
        assert audio["bytes"] == len(data) == landed.stat().st_size

    def test_record_returns_store_locator(self, tmp_path: Path) -> None:
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\xff\xfb\x90\x00" * 8)
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": "hi"}
        asyncio.run(_handler(store, src)(msg, ws))

        audio = next(p for p in sent if p["type"] == "audio")
        assert "name" in audio and "path" in audio
        assert "data" not in audio  # no base64 audio frame crosses the wire

    def test_nondefault_elevenlabs_rate_warns_without_changing_recording(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "source.mp3"
        data = b"\xff\xfb\x90\x00" * 8
        src.write_bytes(data)
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        asyncio.run(
            _handler(store, src)(
                {
                    "id": "r1",
                    "text": "hi",
                    "provider": "elevenlabs",
                    "rate": 120,
                },
                ws,
            )
        )

        ack, audio = sent
        assert "warning" not in ack
        assert (
            audio["warning"] == "ElevenLabs ignores the requested speech rate (120%)."
        )
        assert (store.root / str(audio["name"])).read_bytes() == data

    @pytest.mark.parametrize("mib", [1, 3, 5])
    def test_arbitrarily_long_record_has_no_ceiling(
        self, tmp_path: Path, mib: int
    ) -> None:
        data = b"\x01" * (mib * 1024 * 1024)
        src = tmp_path / "src.mp3"
        src.write_bytes(data)
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": f"len{mib}"}
        asyncio.run(_handler(store, src)(msg, ws))

        audio = next(p for p in sent if p["type"] == "audio")
        assert audio["bytes"] == mib * 1024 * 1024

    def test_named_record_lands_under_that_name(self, tmp_path: Path) -> None:
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\xff\xfb\x90\x00" * 4)
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": "greeting.mp3",
        }
        asyncio.run(_handler(store, src)(msg, ws))

        audio = next(p for p in sent if p["type"] == "audio")
        assert audio["name"] == "greeting.mp3"
        assert Path(str(audio["path"])).name == "greeting.mp3"

    def test_client_close_mid_transfer_does_not_crash_daemon(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\xff\xfb\x90\x00" * 10)
        # Ack succeeds; the terminal 'audio' reply hits a vanished client.
        ws = MagicMock()
        ws.send_json = AsyncMock(side_effect=[None, WebSocketDisconnect()])

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": "hi"}
        # Must not raise -- a client disconnect is a normal end-of-request.
        asyncio.run(_handler(_store(tmp_path), src)(msg, ws))
        assert ws.send_json.await_count == 2

    def test_client_close_mid_transfer_daemon_serves_next_connection(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """After a client vanishes mid-record, a NEW connection still works."""
        from starlette.testclient import TestClient

        from punt_vox.daemon.bare_app import DaemonApp
        from punt_vox.daemon.synthesis import SynthesisPipeline

        async def fake_synth(
            _self: SynthesisPipeline, _text: str, _spec: object
        ) -> SynthesisOutcome:
            src = tmp_path / "synth.mp3"
            src.write_bytes(b"\xff\xfb\x90\x00" * 8)
            return SynthesisOutcome(path=src, cached=False)

        monkeypatch.setattr(SynthesisPipeline, "synthesize_to_file", fake_synth)
        # The held choice comes from a fake catalogue, not this machine's keys.
        monkeypatch.setattr(
            VoiceSelector,
            "installed",
            classmethod(
                lambda cls: cls(
                    FakeCatalogue(), SelectionStore(tmp_path / "selection.json")
                )
            ),
        )

        app = DaemonApp().app()
        with TestClient(app) as client:
            with client.websocket_connect("/ws") as ws1:
                ws1.send_json({"type": "record", "id": "r1", "text": "hi"})
                assert ws1.receive_json()["type"] == "recording"
                # Exit the context = close mid-transfer, before the 'audio' frame.

            with client.websocket_connect("/ws") as ws2:
                ws2.send_json({"type": "health"})
                assert ws2.receive_json()["type"] == "health"

    def test_client_gone_before_ack_skips_synthesis(self, tmp_path: Path) -> None:
        """A client gone before the ack skips synthesis and writes no file."""
        synth = MagicMock()
        synth.synthesize_to_file = AsyncMock(
            return_value=SynthesisOutcome(path=tmp_path / "x.mp3", cached=False)
        )
        store = _store(tmp_path)
        handler = RecordHandler(synthesis=synth, store=store, defaults=held_defaults())
        ws = MagicMock()
        # The ack itself hits a vanished client.
        ws.send_json = AsyncMock(side_effect=WebSocketDisconnect())

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": "hi"}
        asyncio.run(handler(msg, ws))

        synth.synthesize_to_file.assert_not_called()
        assert not store.root.exists() or not any(store.root.iterdir())

    def test_no_partial_file_on_synthesis_error(self, tmp_path: Path) -> None:
        synth = MagicMock()
        synth.synthesize_to_file = AsyncMock(side_effect=RuntimeError("boom"))
        store = _store(tmp_path)
        handler = RecordHandler(synthesis=synth, store=store, defaults=held_defaults())
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": "hi"}
        asyncio.run(handler(msg, ws))

        error = next(p for p in sent if p["type"] == "error")
        # A non-OSError synthesis fault carries no relative form -- the wire gets
        # the generic verdict; the raw "boom" goes to the log via logger.exception.
        assert error["message"] == "operation failed"
        assert not store.root.exists() or not any(store.root.glob("*.mp3"))

    def test_store_failure_sends_terminal_error_after_ack(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed store write completes the acknowledged request with an error."""
        source = tmp_path / "source.mp3"
        source.write_bytes(b"audio")
        store = _store(tmp_path)
        place = MagicMock(side_effect=RuntimeError("private store failure"))
        monkeypatch.setattr(RecordStore, "place", place)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": "hi"}
        asyncio.run(_handler(store, source)(msg, ws))

        assert [frame["type"] for frame in sent] == ["recording", "error"]
        assert sent[-1] == {
            "type": "error",
            "id": "r1",
            "message": "operation failed",
        }
        place.assert_called_once_with(source=source, text="hi", name=None)
        assert not source.exists()
        assert not store.root.exists()

    @pytest.mark.parametrize(
        "rejection",
        [
            ProviderAuthError.rejected("elevenlabs", 401),
            CaBundleError("SSL_CERT_FILE names a CA bundle that cannot be loaded"),
            UnknownProviderError.unknown("ploly", ["elevenlabs", "polly"]),
        ],
        ids=["auth", "ca-bundle", "unknown-provider"],
    )
    def test_caller_error_crosses_the_wire_verbatim(
        self, rejection: ValueError, tmp_path: Path
    ) -> None:
        """A rejection the caller can act on is not laundered to a fault.

        The same closed set the synthesize handler sends verbatim: a record that
        fails for a rejected key or a bad CA bundle says so, rather than
        "operation failed".
        """
        synth = MagicMock()
        synth.synthesize_to_file = AsyncMock(side_effect=rejection)
        handler = RecordHandler(
            synthesis=synth, store=_store(tmp_path), defaults=held_defaults()
        )
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "provider": "elevenlabs",
        }
        asyncio.run(handler(msg, ws))

        assert sent[-1] == {"type": "error", "id": "r1", "message": str(rejection)}

    @pytest.mark.parametrize(
        "text", ["", "  ", "\t\n"], ids=["empty", "spaces", "tab-nl"]
    )
    def test_blank_text_is_an_error(self, tmp_path: Path, text: str) -> None:
        """Whitespace-only text is rejected before the ack like "", so no
        provider call is made and nothing lands in the store."""
        synth = MagicMock()
        synth.synthesize_to_file = AsyncMock(
            side_effect=RuntimeError("provider rejected blank text")
        )
        handler = RecordHandler(
            synthesis=synth, store=_store(tmp_path), defaults=held_defaults()
        )
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": text,
            "provider": "elevenlabs",
        }
        asyncio.run(handler(msg, ws))

        assert sent == [{"type": "error", "id": "r1", "message": "empty text"}]
        synth.synthesize_to_file.assert_not_called()

    def test_surrogate_is_rejected_before_recording_ack(self, tmp_path: Path) -> None:
        synth = MagicMock(spec=SynthesisPipeline)
        handler = RecordHandler(
            synthesis=synth, store=_store(tmp_path), defaults=held_defaults()
        )
        ws, sent = _capturing_ws()

        asyncio.run(
            handler(
                {
                    "type": "record",
                    "id": "r1",
                    "text": "left\ud800right",
                    "provider": "espeak",
                },
                ws,
            )
        )

        assert sent == [
            {"type": "error", "id": "r1", "message": "text must be valid UTF-8"}
        ]
        synth.synthesize_to_file.assert_not_called()

    async def test_empty_normalized_text_rejects_after_ack(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _store(tmp_path)
        ws, sent = _capturing_ws()
        handler = RecordHandler(
            synthesis=SynthesisPipeline(
                backend=SynthesisBackend(),
                discards=OutputDiscard,
                playback_mutex=asyncio.Lock(),
            ),
            store=store,
            defaults=held_defaults(),
        )
        cache_lookup = MagicMock(side_effect=AssertionError("unexpected cache lookup"))
        provider_factory = MagicMock(
            side_effect=AssertionError("unexpected provider call")
        )
        monkeypatch.setattr(
            "punt_vox.daemon.synthesis_backend.SynthesisCache.for_request", cache_lookup
        )
        monkeypatch.setattr(
            "punt_vox.daemon.synthesis_backend.get_provider", provider_factory
        )

        await handler(
            {"type": "record", "id": "r1", "text": "[warm]", "provider": "openai"},
            ws,
        )

        assert sent == [
            {"type": "recording", "id": "r1"},
            {"type": "error", "id": "r1", "message": "empty text after normalization"},
        ]
        cache_lookup.assert_not_called()
        provider_factory.assert_not_called()
        assert not store.root.exists()

    @pytest.mark.parametrize("rate", [0, -10])
    def test_nonpositive_rate_is_an_error(self, tmp_path: Path, rate: int) -> None:
        """A wire rate of 0 or below is rejected before the ack, so no provider
        call is made and nothing lands in the store."""
        synth = MagicMock()
        synth.synthesize_to_file = AsyncMock()
        store = _store(tmp_path)
        handler = RecordHandler(synthesis=synth, store=store, defaults=held_defaults())
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "provider": "elevenlabs",
            "rate": rate,
        }
        asyncio.run(handler(msg, ws))

        assert sent == [
            {
                "type": "error",
                "id": "r1",
                "message": f"rate must be greater than 0, got {rate}",
            }
        ]
        synth.synthesize_to_file.assert_not_called()
        assert not store.root.exists() or not any(store.root.iterdir())

    def test_non_string_voice_is_a_clean_error(self, tmp_path: Path) -> None:
        """A non-string typed field yields an error frame before the ack; the
        parse must not escape the handler and tear the connection down."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "voice": 123,
        }
        asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert sent[-1]["id"] == "r1"
        assert "must be a string" in str(sent[-1]["message"])
        assert not any(p["type"] in ("recording", "audio") for p in sent)

    def test_non_string_text_is_a_clean_error(self, tmp_path: Path) -> None:
        """A non-string required text yields an error before the ack; 123 must
        not coerce to "123", the connection stays up, and no file lands."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {"type": "record", "id": "r1", "text": 123}
        asyncio.run(_handler(store, src)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert sent[-1]["id"] == "r1"
        assert "must be a string" in str(sent[-1]["message"])
        assert not any(p["type"] in ("recording", "audio") for p in sent)
        assert not store.root.exists() or not any(store.root.iterdir())

    def test_non_string_name_is_a_clean_error(self, tmp_path: Path) -> None:
        """A non-string name yields an error before the ack; 123 must not become
        the filename "123", the connection stays up, and no file lands."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": 123,
        }
        asyncio.run(_handler(store, src)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert sent[-1]["id"] == "r1"
        assert "name must be a string" in str(sent[-1]["message"])
        assert not any(p["type"] in ("recording", "audio") for p in sent)
        assert not store.root.exists() or not any(store.root.iterdir())

    def test_empty_wire_name_rejected_before_ack(self, tmp_path: Path) -> None:
        """An explicit wire name "" is rejected, not silently content-addressed."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": "",
        }
        asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert "empty" in str(sent[-1]["message"])
        assert not any(p["type"] in ("recording", "audio") for p in sent)

    def test_whitespace_wire_name_rejected_before_ack(self, tmp_path: Path) -> None:
        """A whitespace-only wire name is refused, so no blank-id take lands."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        store = _store(tmp_path)
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": "  ",
        }
        asyncio.run(_handler(store, src)(msg, ws))

        assert sent == [
            {
                "type": "error",
                "id": "r1",
                "message": "recording name must not be empty or whitespace",
            }
        ]
        assert not store.root.exists() or not any(store.root.iterdir())

    @pytest.mark.parametrize("root_exists", [True, False])
    def test_overlong_wire_name_rejected_before_synthesis(
        self, tmp_path: Path, *, root_exists: bool
    ) -> None:
        store = _store(tmp_path)
        if root_exists:
            store.root.mkdir()
        synth = MagicMock()
        source = tmp_path / "source.mp3"
        source.write_bytes(b"audio")
        synth.synthesize_to_file = AsyncMock(
            return_value=SynthesisOutcome(path=source, cached=False)
        )
        handler = RecordHandler(synthesis=synth, store=store, defaults=held_defaults())
        ws, sent = _capturing_ws()
        name = OverlongNameProbe(tmp_path).shortest()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": name,
        }
        asyncio.run(handler(msg, ws))

        synth.synthesize_to_file.assert_not_called()
        assert sent == [
            {
                "type": "error",
                "id": "r1",
                "message": "recording name is too long for the recordings filesystem",
            }
        ]
        assert not any(store.root.iterdir())

    def test_record_name_probe_permission_error_is_a_safe_fault(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _store(tmp_path)
        dest = store.root / "take.mp3"
        real_stat = Path.stat

        def denied(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == dest:
                raise PermissionError(errno.EACCES, "permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        monkeypatch.setattr(Path, "stat", denied)
        synth = MagicMock()
        synth.synthesize_to_file = AsyncMock()
        ws, sent = _capturing_ws()
        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": dest.name,
        }

        asyncio.run(
            RecordHandler(synthesis=synth, store=store, defaults=held_defaults())(
                msg, ws
            )
        )

        synth.synthesize_to_file.assert_not_called()
        assert sent == [{"type": "error", "id": "r1", "message": "operation failed"}]

    def test_absolute_name_rejected_before_ack(self, tmp_path: Path) -> None:
        """An absolute name over the wire is refused before the ack (P1)."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": "/etc/passwd",
        }
        asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert "absolute" in str(sent[-1]["message"])
        # Rejected before the ack -- no recording/audio frame was sent.
        assert not any(p["type"] in ("recording", "audio") for p in sent)

    def test_traversal_name_rejected_before_ack(self, tmp_path: Path) -> None:
        """A traversing name over the wire is refused before the ack (P1)."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": "../../etc/cron.d/x",
        }
        asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        assert sent[-1]["type"] == "error"
        assert not any(p["type"] in ("recording", "audio") for p in sent)

    def test_nul_name_is_a_clean_error(self, tmp_path: Path) -> None:
        """A NUL-bearing name yields an error frame, never a crash or hang."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "name": "bad\x00name.mp3",
        }
        # Must not raise -- a malformed name is a clean error, never a hang.
        asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        assert any(p["type"] == "error" for p in sent)
        assert not any(p["type"] == "audio" for p in sent)

    def test_rejected_hostile_name_logs_one_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A blocked hostile name emits exactly one audit WARNING with the id.

        The rejection is the security-relevant event: an operator grepping
        vox.log must see the blocked probe. Containment behavior is unchanged --
        the error frame still names the reason and no ack/audio is sent.
        """
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "rej-9",
            "text": "hi",
            "name": "/etc/passwd",
        }
        with caplog.at_level(logging.WARNING):
            asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "rej-9" in warnings[0].getMessage()
        assert sent[-1]["type"] == "error"
        assert "absolute" in str(sent[-1]["message"])

    def test_control_char_name_rejected_and_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A newline-bearing name is refused, audit-logged, and never echoed raw.

        The rejection emits one WARNING without private name details.
        """
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\x00")
        ws, sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "rej-nl",
            "text": "hi",
            "name": "bad\nINJECTED.mp3",
        }
        with caplog.at_level(logging.WARNING):
            asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "rej-nl" in warnings[0].getMessage()
        assert "INJECTED" not in caplog.text
        assert "invalid_request" in warnings[0].getMessage()
        assert sent[-1]["type"] == "error"
        assert "non-printable" in str(sent[-1]["message"])
        assert not any(p["type"] in ("recording", "audio") for p in sent)

    def test_successful_record_logs_info_not_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A clean record logs its INFO line and emits no rejection WARNING."""
        src = tmp_path / "src.mp3"
        src.write_bytes(b"\xff\xfb\x90\x00" * 8)
        ws, _sent = _capturing_ws()

        msg: dict[str, object] = {
            "type": "record",
            "id": "r1",
            "text": "hi",
            "voice": "private-voice-marker",
            "provider": "private-provider-marker",
            "name": "private-name-marker",
        }
        with caplog.at_level(logging.DEBUG, logger="punt_vox"):
            asyncio.run(_handler(_store(tmp_path), src)(msg, ws))

        assert "private-voice-marker" not in caplog.text
        assert "private-provider-marker" not in caplog.text
        assert "private-name-marker" not in caplog.text
        assert any(
            r.levelno == logging.INFO and "Record:" in r.getMessage()
            for r in caplog.records
        )
        assert not [r for r in caplog.records if r.levelno == logging.WARNING]
