"""Producers and album fixtures for the creation tests."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.prompts import PromptSet
from punt_vox.daemon.programs.album_tags import AlbumTags
from punt_vox.daemon.programs.creation import AlbumRequest
from punt_vox.daemon.programs.filesystem_store import FilesystemProgramStore
from punt_vox.daemon.programs.mp3_file import write_tags
from punt_vox.daemon.programs.part import Part
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
    ProducerUnavailableError,
)

from .conftest import seed_album

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from punt_vox.daemon.programs.album_manifest import AlbumManifest
    from punt_vox.daemon.programs.audio_tags import AudioTags
    from punt_vox.daemon.programs.part_entry import PartEntry
    from punt_vox.daemon.programs.producer import PartSpec
    from punt_vox.daemon.programs.store import PartStore

__all__ = [
    "FaultyRecordStore",
    "GatedProducer",
    "ScriptedProducer",
    "album_request",
    "always_transient",
    "faulty_record_request",
    "refused",
    "twelve_prompts",
]


def twelve_prompts(theme: str = "jazz") -> PromptSet:
    """Return a prompt set with twelve distinct variations."""
    return PromptSet.from_agent(
        f"{theme} base", [f"{theme} variation {i}" for i in range(1, 13)]
    )


def album_request(root: Path, prompts: PromptSet | None = None) -> AlbumRequest:
    """Seed an empty album under ``root`` and return a request to fill it."""
    locator = seed_album(root)
    store = FilesystemProgramStore(root).open(locator)
    return AlbumRequest(
        store=store,
        tags=AlbumTags(style="techno", vibe="ambient"),
        prompts=prompts or twelve_prompts(),
    )


@final
class FaultyRecordStore:
    """A part store whose ``record`` raises for the chosen track indices."""

    __slots__ = ("_faulty", "_filename", "_filename2", "_inner", "_message", "_raises")
    _message: str
    _filename: str | None
    _filename2: str | None
    _raises: Exception | None
    _inner: PartStore
    _faulty: dict[int, int]

    def __new__(
        cls,
        inner: PartStore,
        *faulty: int,
        times: int = 1_000,
        message: str = "No space left on device",
        filename: str | None = None,
        filename2: str | None = None,
        raises: Exception | None = None,
    ) -> Self:
        """Fail ``record`` for each ``faulty`` index its first ``times`` calls.

        ``filename`` and ``filename2`` ride on the ``OSError`` as the failing
        paths, the way the operating system reports them; ``raises`` replaces
        the ``OSError`` with another fault.
        """
        self = super().__new__(cls)
        self._message = message
        self._filename = filename  # None: the error names no file, like a full disk
        self._filename2 = filename2
        self._raises = raises
        self._inner = inner
        self._faulty = dict.fromkeys(faulty, times)
        return self

    def ready_parts(self) -> tuple[Part, ...]:
        return self._inner.ready_parts()

    def next_index(self) -> int:
        return self._inner.next_index()

    def write_target(self, index: int) -> Path:
        return self._inner.write_target(index)

    def tags_of(self, audio: Path) -> AudioTags:
        return self._inner.tags_of(audio)

    def length_of(self, audio: Path) -> int | None:
        return self._inner.length_of(audio)

    def record(self, entry: PartEntry) -> None:
        if self._faulty.get(entry.index, 0) > 0:
            self._faulty[entry.index] -= 1
            if self._raises is not None:
                raise self._raises
            raise OSError(28, self._message, self._filename, None, self._filename2)
        self._inner.record(entry)

    def manifest(self) -> AlbumManifest:
        return self._inner.manifest()

    def prepare(self) -> None:
        self._inner.prepare()


def faulty_record_request(root: Path, *faulty: int, times: int = 1_000) -> AlbumRequest:
    """Return an album request whose store fails to record ``faulty`` tracks."""
    request = album_request(root)
    store = FaultyRecordStore(request.store, *faulty, times=times)
    return replace(request, store=store)


@final
class GatedProducer:
    """Hold every request until released, recording how many run at once."""

    __slots__ = ("_gates", "in_flight", "max_in_flight", "started")
    _gates: dict[int, asyncio.Event]
    started: list[int]
    in_flight: int
    max_in_flight: int

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._gates = {}
        self.started = []
        self.in_flight = 0
        self.max_in_flight = 0
        return self

    def release(self, index: int) -> None:
        """Let the request for track ``index`` finish."""
        self._gates.setdefault(index, asyncio.Event()).set()

    def release_all(self) -> None:
        """Let every current and future request finish."""
        for index in range(1, 13):
            self.release(index)

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        self.started.append(spec.index)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await self._gates.setdefault(spec.index, asyncio.Event()).wait()
        finally:
            self.in_flight -= 1
        target.write_bytes(b"audio")
        write_tags(spec.tags, target)
        return Part(target.name, spec.index)


@final
class ScriptedProducer:
    """Fail each track by a per-index script, then succeed; count every call."""

    __slots__ = ("_script", "calls")
    _script: Callable[[int, int], Exception | None]
    calls: dict[int, int]

    def __new__(cls, script: Callable[[int, int], Exception | None]) -> Self:
        """``script(index, call_number)`` returns the error to raise, or None."""
        self = super().__new__(cls)
        self._script = script
        self.calls = {}
        return self

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        call = self.calls.get(spec.index, 0) + 1
        self.calls[spec.index] = call
        await asyncio.sleep(0)
        error = self._script(spec.index, call)
        if error is not None:
            raise error
        target.write_bytes(b"audio")
        write_tags(spec.tags, target)
        return Part(target.name, spec.index)


def always_transient(index: int) -> Callable[[int, int], Exception | None]:
    """Return a script under which track ``index`` always fails transiently."""

    def script(track: int, _call: int) -> Exception | None:
        return (
            ProducerTransientError("429 Too Many Requests") if track == index else None
        )

    return script


def unavailable(_track: int, _call: int) -> Exception | None:
    """Fail every request the way a rejected key does: nothing can be made."""
    return ProducerUnavailableError("401 unauthorized")


def refused(index: int) -> Callable[[int, int], Exception | None]:
    """Return a script under which track ``index`` is refused outright."""

    def script(track: int, _call: int) -> Exception | None:
        return ProducerBadInputError("bad_prompt") if track == index else None

    return script
