"""``music create --program``: tracks added to an album that has tracks already."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Self, cast, final

import pytest
from _audio_files import SilentProducer
from _waiting import until
from remove_album.daemon import running

from punt_vox.daemon.programs import album_indexer
from punt_vox.daemon.programs.album_id import AlbumId
from punt_vox.daemon.programs.creation import part_attempts
from punt_vox.daemon.programs.producer_errors import (
    ProducerBadInputError,
    ProducerTransientError,
)

from .conftest import settle, write_mp3

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from remove_album.daemon import MusicDaemon

    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.producer import PartSpec

_VARIATIONS = [f"variation {i}" for i in range(1, 13)]
_ALL = [f"base {variation}" for variation in _VARIATIONS]


@final
class _Provider:
    """Make real tracks but for the prompts in ``out`` and ``refused``; log each one.

    A prompt in ``first`` does not wait for the ``gate``.
    """

    __slots__ = ("_silent", "first", "gate", "out", "paid", "refused")
    _silent: SilentProducer
    first: set[str]
    gate: asyncio.Event
    out: set[str]
    paid: list[str]
    refused: set[str]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._silent = SilentProducer(200)
        self.first = set()
        self.gate = asyncio.Event()
        self.gate.set()
        self.out = set()
        self.paid = []
        self.refused = set()
        return self

    async def produce(self, spec: PartSpec, target: Path) -> Part:
        await until(lambda: self.gate.is_set() or spec.prompt in self.first)
        if spec.prompt in self.out:
            raise ProducerTransientError("503")
        if spec.prompt in self.refused:
            raise ProducerBadInputError("bad_prompt")
        self.paid.append(spec.prompt)
        return await self._silent.produce(spec, target)


@pytest.fixture(autouse=True)
def _at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Look at the folders every few milliseconds, and retry without a wait."""
    monkeypatch.setattr(album_indexer, "REFRESH_SECONDS", 0.01)
    monkeypatch.setattr(part_attempts, "_FIRST_WAIT_SECONDS", 0.0)


def _copied_in(folder: Path, names: Iterable[str]) -> dict[str, str]:
    """Write the user's MP3s, each with other tags; return their checksums."""
    for name in names:
        write_mp3(folder / name, album=folder.name, genre=name)
    return _checksums(folder)


def _checksums(folder: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in folder.glob("*.mp3")
    }


def _parts(folder: Path) -> list[dict[str, object]]:
    text = (folder / "manifest.json").read_text()
    return cast("list[dict[str, object]]", json.loads(text)["parts"])


def _prompts(folder: Path) -> list[str]:
    """Return the prompt of each finished track that has one, sorted."""
    ready = [part for part in _parts(folder) if part["status"] == "ready"]
    return sorted(str(part["prompt"]) for part in ready if "prompt" in part)


async def _indexed(folder: Path, files: Iterable[str]) -> None:
    """Wait until the folder's manifest lists exactly ``files``."""
    manifest, wanted = folder / "manifest.json", set(files)
    await until(
        lambda: (
            manifest.exists() and {part["file"] for part in _parts(folder)} == wanted
        )
    )


async def _add(
    daemon: MusicDaemon, program: str, variations: list[str] | None = None
) -> dict[str, object]:
    """Ask for the script's tracks in ``program``; return the reply at once."""
    return await daemon.ask(
        "program_create",
        program=program,
        base_prompt="base",
        variations=_VARIATIONS if variations is None else variations,
    )


async def _ended(daemon: MusicDaemon) -> None:
    await until(lambda: not daemon.service.creator.making())


@pytest.mark.parametrize("numbers", [(2, 3, 4, 5, 6), (1, 2, 4, 5)])
async def test_no_file_the_user_copied_in_is_written_over(
    root: Path, numbers: tuple[int, ...]
) -> None:
    folder, provider = root / "Mix", _Provider()
    mine = _copied_in(folder, [f"{n:03d}.mp3" for n in numbers])
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        await _add(daemon, "Mix")
        await _ended(daemon)
        after = _checksums(folder)
        assert {name: after.get(name) for name in mine} == mine
        assert len(after) == len(mine) + 12
        assert (sorted(provider.paid), _prompts(folder)) == (sorted(_ALL),) * 2
        assert len(_parts(folder)) == len(mine) + 12


async def test_the_same_command_after_an_outage_makes_only_what_is_missing(
    root: Path,
) -> None:
    folder, provider = root / "Mix", _Provider()
    mine = _copied_in(folder, [f"song{n}.mp3" for n in range(1, 5)])
    lost = {_ALL[5], _ALL[7]}
    provider.out = set(lost)
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        await _add(daemon, "Mix")
        await _ended(daemon)
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unmade"]) == (14, 2)

        # Numbered first by its tag, so every track's number changes.
        write_mp3(folder / "another.mp3", album="Mix", track="1")
        await until(lambda: "another.mp3" in (folder / "manifest.json").read_text())
        for made in folder.glob("0*.mp3"):
            settle(made)
        kept = _checksums(folder)
        provider.out, provider.paid = set(), []
        await _add(daemon, "Mix")
        await _ended(daemon)
        after = _checksums(folder)
        assert sorted(provider.paid) == sorted(lost)
        assert {name: after.get(name) for name in kept} == kept
        assert len(after) == 4 + 1 + 12
        (row,) = (await daemon.listed()).values()
        assert row["unmade"] == 0

        provider.paid = []
        assert (await _add(daemon, "Mix"))["applied"] is False
        assert provider.paid == []


async def test_one_prompt_adds_one_track_to_an_album_vox_made(root: Path) -> None:
    provider = _Provider()
    async with running(root, provider) as daemon:
        album_id = await daemon.create("techno")
        await _ended(daemon)
        (folder,) = root.iterdir()
        before = _checksums(folder)
        provider.paid = []
        reply = await _add(daemon, album_id, [])
        await _ended(daemon)
        after = _checksums(folder)
        assert (reply["started"], provider.paid) == ([13], ["base"])
        assert after.keys() - before.keys() == {"013.mp3"}
        assert (await _add(daemon, album_id, []))["applied"] is False


async def test_one_prompt_adds_one_track_to_an_album_copied_in(root: Path) -> None:
    folder, provider = root / "Mix", _Provider()
    mine = _copied_in(folder, ["a.mp3", "b.mp3"])
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        await _add(daemon, "Mix", [])
        await _ended(daemon)
        assert (provider.paid, _prompts(folder)) == (["base"], ["base"])
        assert _checksums(folder).keys() - mine.keys() == {"003.mp3"}


async def test_two_identical_requests_at_once_pay_once(root: Path) -> None:
    folder, provider = root / "Mix", _Provider()
    mine = _copied_in(folder, ["a.mp3", "b.mp3"])
    provider.gate.clear()
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        first = await _add(daemon, "Mix")
        again = await _add(daemon, "Mix")
        provider.gate.set()
        await _ended(daemon)
        assert (first["applied"], again["applied"]) == (True, False)
        assert sorted(provider.paid) == sorted(_ALL)


async def test_a_failed_track_is_not_made_again(root: Path) -> None:
    folder, provider = root / "Mix", _Provider()
    mine = _copied_in(folder, ["a.mp3", "b.mp3"])
    provider.refused = {_ALL[3]}
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        await _add(daemon, "Mix")
        await _ended(daemon)
        provider.refused = set()
        assert (await _add(daemon, "Mix"))["applied"] is False
        assert _ALL[3] not in provider.paid


@pytest.mark.parametrize("refused", [set[str](), {_ALL[1]}])
async def test_a_file_the_user_adds_while_tracks_are_made_is_not_written_over(
    root: Path, refused: set[str]
) -> None:
    """The file takes the name of a track that ends finished or failed."""
    folder, provider = root / "Mix", _Provider()
    provider.refused = refused
    made = sorted(set(_ALL) - refused)
    mine = _copied_in(folder, ["a.mp3", "b.mp3"])
    provider.gate.clear()
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        await _add(daemon, "Mix")
        mine = _copied_in(folder, ["004.mp3"])
        provider.gate.set()
        await _ended(daemon)
        after = _checksums(folder)
        assert {name: after.get(name) for name in mine} == mine
        assert len(after) == len(mine) + len(made)
        for name in after:
            settle(folder / name)
        await until(
            lambda: after.keys() <= {str(part["file"]) for part in _parts(folder)}
        )
        assert _prompts(folder) == made
        provider.paid = []
        assert (await _add(daemon, "Mix"))["applied"] is False


async def test_a_file_of_the_users_is_not_taken_for_a_track_already_made(
    root: Path,
) -> None:
    """A creation without a program finds the user's 003.mp3, not indexed yet."""
    provider = _Provider()
    provider.out = {f"techno {variation}" for variation in _VARIATIONS[2:]}
    async with running(root, provider) as daemon:
        await daemon.create("techno")
        await _ended(daemon)
        (folder,) = root.iterdir()
        write_mp3(folder / "003.mp3", album="Mine")
        settle(folder / "003.mp3", age=0)  # still being copied, so not indexed
        mine = _checksums(folder)["003.mp3"]
        provider.out, provider.paid = set(), []
        await daemon.create("techno")
        await _ended(daemon)
        assert "techno variation 3" in provider.paid
        assert _checksums(folder)["003.mp3"] == mine


# A distinct stem keeps the uppercase case from overwriting 005.mp3 on macOS.
@pytest.mark.parametrize("name", ["song5.mp3", "05.mp3", "005a.MP3", "other.mp3"])
async def test_a_file_that_arrives_between_two_tracks_costs_no_track_its_prompt(
    root: Path, name: str
) -> None:
    """The file is numbered among the finished tracks, so their numbers change."""
    folder, provider = root / "Mix", _Provider()
    for n in range(1, 5):
        write_mp3(folder / f"song{n}.mp3", album="Mix", track=str(n))
    mine = _checksums(folder)
    provider.first = set(_ALL[:2])
    provider.gate.clear()
    async with running(root, provider) as daemon:
        await _indexed(folder, mine)
        await _add(daemon, "Mix")
        await _indexed(folder, {*mine, "005.mp3", "006.mp3"})
        for made in ("005.mp3", "006.mp3"):
            settle(folder / made)
        write_mp3(folder / name, album="Mix", track="5")
        await _indexed(folder, {*mine, "005.mp3", "006.mp3", name})
        provider.gate.set()
        await _ended(daemon)
        parts = _parts(folder)
        assert _prompts(folder) == sorted(_ALL)
        assert len({part["index"] for part in parts}) == len(parts) == 4 + 1 + 12
        provider.paid = []
        assert (await _add(daemon, "Mix"))["applied"] is False
        assert provider.paid == []


async def test_a_file_that_is_renumbered_does_not_take_the_number_of_a_track_to_make(
    root: Path,
) -> None:
    """After a restart, when nothing in memory says which track is missing."""
    lost, provider = "techno variation 4", _Provider()
    provider.first = {"techno variation 1", "techno variation 2"}
    provider.gate.clear()
    async with running(root, provider) as daemon:
        await daemon.create("techno")
        (folder,) = root.iterdir()
        await _indexed(folder, ["001.mp3", "002.mp3"])
        write_mp3(folder / "003.mp3")
        await _indexed(folder, ["001.mp3", "002.mp3", "003.mp3"])
        provider.first.add("techno variation 3")
        await _indexed(folder, ["001.mp3", "002.mp3", "003.mp3", "003-1.mp3"])
        provider.out = {lost}
        provider.gate.set()
        await _ended(daemon)
    provider.out, provider.paid = set(), []
    async with running(root, provider) as daemon:
        await daemon.create("techno")
        await _ended(daemon)
        assert provider.paid == [lost]
        assert len(_prompts(folder)) == 12


@pytest.mark.parametrize(
    ("is_made_by_vox", "restarts", "fails_again"),
    [
        (True, False, False),
        (True, True, False),
        (False, False, False),
        (False, False, True),
    ],
)
async def test_a_file_with_the_number_of_an_unmade_track_is_not_that_track(
    root: Path, *, is_made_by_vox: bool, restarts: bool, fails_again: bool
) -> None:
    lost, provider = "techno variation 6", _Provider()
    provider.out = {lost}
    async with AsyncExitStack() as stack:
        daemon = await stack.enter_async_context(running(root, provider))
        await daemon.create("jazz")
        await _ended(daemon)
        (jazz,) = root.iterdir()
        await daemon.create("techno")
        await _ended(daemon)
        (folder,) = (path for path in root.iterdir() if path != jazz)
        arrived = folder / "006.mp3"
        assert not arrived.exists()
        if is_made_by_vox:
            arrived.write_bytes((jazz / "006.mp3").read_bytes())
            settle(arrived)
        else:
            write_mp3(arrived)
        await until(lambda: "006.mp3" in {part["file"] for part in _parts(folder)})
        if restarts:
            await stack.pop_all().aclose()
            daemon = await stack.enter_async_context(running(root, provider))
        if fails_again:  # with the number of a track after the script's
            await daemon.create("techno")
            await _ended(daemon)
        provider.out, provider.paid = set(), []
        await daemon.create("techno")
        await _ended(daemon)
        assert provider.paid == [lost]
        assert len(_parts(folder)) == 13


@pytest.mark.parametrize("has_file", [False, True])
async def test_an_unmade_track_does_not_make_another_with_its_prompt_again(
    root: Path, *, has_file: bool
) -> None:
    """In an album whose tracks do not say what prompt they were made from."""
    provider = _Provider()
    script: dict[str, object] = {
        "base_prompt": "base",
        "variations": [*_VARIATIONS[:11], _VARIATIONS[0]],
    }
    async with running(root, provider) as daemon:
        await daemon.ask("program_create", **script)
        await _ended(daemon)
    (folder,) = root.iterdir()
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["parts"] = [part for part in manifest["parts"] if part["index"] != 12]
    for part in manifest["parts"]:
        del part["prompt"]
        write_mp3(folder / part["file"])
    (folder / "manifest.json").write_text(json.dumps(manifest))
    (folder / "012.mp3").unlink()
    provider.out, provider.paid = {_ALL[0]}, []
    async with running(root, provider) as daemon:
        await daemon.ask("program_create", **script)
        await _ended(daemon)
        if has_file:  # so the track fails once more under another number
            write_mp3(folder / "012.mp3")
            await until(lambda: "012.mp3" in {part["file"] for part in _parts(folder)})
            await daemon.ask("program_create", **script)
            await _ended(daemon)
        provider.out = set()
        await daemon.ask("program_create", **script)
        await _ended(daemon)
        assert provider.paid == [_ALL[0]]


_TWICE: dict[str, object] = {  # tracks 1 and 12 have one prompt
    "base_prompt": "base",
    "variations": [*_VARIATIONS[:11], _VARIATIONS[0]],
}


async def _made_without(root: Path, provider: _Provider, lost: set[int]) -> Path:
    """Make the album of ``_TWICE``; return its folder without the ``lost`` tracks."""
    async with running(root, provider) as daemon:
        await daemon.ask("program_create", **_TWICE)
        await _ended(daemon)
    (folder,) = root.iterdir()
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["parts"] = [p for p in manifest["parts"] if p["index"] not in lost]
    (folder / "manifest.json").write_text(json.dumps(manifest))
    for number in lost:
        (folder / f"{number:03d}.mp3").unlink()
    return folder


@pytest.mark.parametrize("has_file", [False, True])
@pytest.mark.parametrize("is_refused", [False, True])
async def test_another_script_leaves_an_unmade_track_whose_prompt_another_track_has(
    root: Path, *, has_file: bool, is_refused: bool
) -> None:
    provider = _Provider()
    folder = await _made_without(root, provider, {12})
    provider.out = {_ALL[0]}
    async with running(root, provider) as daemon:
        reply = await daemon.ask("program_create", **_TWICE)
        await _ended(daemon)
        album_id = AlbumId(str(reply["album_id"]))
        provider.out = set()
        if has_file:
            write_mp3(folder / "012.mp3")
            await until(lambda: "012.mp3" in {part["file"] for part in _parts(folder)})
        other: dict[str, object] = {"program": album_id.value, "base_prompt": "other"}
        assert (await daemon.ask("program_create", **other))["applied"] is True
        await _ended(daemon)
        if is_refused:
            assert (await daemon.ask("program_create", **other))["applied"] is False
        assert list(daemon.service.creator.unmade(album_id)) == [12]
        provider.paid = []
        await daemon.ask("program_create", **_TWICE)
        await _ended(daemon)
        assert provider.paid == [_ALL[0]]
        assert not daemon.service.creator.unmade(album_id)


@pytest.mark.parametrize("number", [1, 12])
async def test_two_unmade_tracks_with_one_prompt_are_both_made(
    root: Path, number: int
) -> None:
    """Though a file of the user's has the number of one of them."""
    provider = _Provider()
    folder = await _made_without(root, provider, {1, 12})
    provider.out = {_ALL[0]}
    async with running(root, provider) as daemon:
        reply = await daemon.ask("program_create", **_TWICE)
        await _ended(daemon)
        album_id = AlbumId(str(reply["album_id"]))
        assert list(daemon.service.creator.unmade(album_id)) == [1, 12]
        name = f"{number:03d}.mp3"
        write_mp3(folder / name)
        await until(lambda: name in {part["file"] for part in _parts(folder)})
        provider.out, provider.paid = set(), []
        await daemon.ask("program_create", **_TWICE)
        await _ended(daemon)
        assert provider.paid == [_ALL[0]] * 2
        assert not daemon.service.creator.unmade(album_id)
        assert len(_prompts(folder)) == 12


async def test_one_of_two_unmade_tracks_with_one_prompt_leaves_the_other_unmade(
    root: Path,
) -> None:
    provider = _Provider()
    await _made_without(root, provider, {1, 12})
    provider.out = {_ALL[0]}
    async with running(root, provider) as daemon:
        album_id = str((await daemon.ask("program_create", **_TWICE))["album_id"])
        await _ended(daemon)
        provider.out, provider.paid = set(), []
        await daemon.ask("program_create", program=album_id, base_prompt=_ALL[0])
        await _ended(daemon)
        assert list(daemon.service.creator.unmade(AlbumId(album_id))) == [12]
        await daemon.ask("program_create", **_TWICE)
        await _ended(daemon)
        assert provider.paid == [_ALL[0]] * 2


@pytest.mark.parametrize("name", ["006.mp3", "013.mp3"])
@pytest.mark.parametrize("is_indexed", [True, False])
async def test_a_track_that_is_there_after_all_is_not_listed_as_unmade(
    root: Path, name: str, *, is_indexed: bool
) -> None:
    lost, provider = "techno variation 6", _Provider()
    async with running(root, provider) as daemon:
        await daemon.create("techno")
        await _ended(daemon)
    (folder,) = root.iterdir()
    track = folder / "006.mp3"
    audio = track.read_bytes()
    _unrecord(folder, lost, "own", is_indexed=True)
    track.unlink()
    provider.out = {lost}
    async with running(root, provider) as daemon:
        await daemon.create("techno")
        await _ended(daemon)
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unmade"]) == (11, 1)
        track = folder / name
        track.write_bytes(audio)
        settle(track, age=60 if is_indexed else 0)
        if is_indexed:
            await until(lambda: lost in _prompts(folder))
        provider.out, provider.paid = set(), []
        await daemon.create("techno")
        await _ended(daemon)
        (entry,) = [part for part in _parts(folder) if part["file"] == name]
        assert entry["index"] == int(track.stem)
        (row,) = (await daemon.listed()).values()
        assert (row["ready"], row["unmade"], provider.paid) == (12, 0, [])


async def test_another_prompt_does_not_take_the_number_of_an_unmade_track(
    root: Path,
) -> None:
    """Also after a restart, when nothing in memory says which track is missing."""
    lost, provider = "techno variation 6", _Provider()
    provider.out = {lost}
    async with running(root, provider) as daemon:
        album_id = await daemon.create("techno")
        await _ended(daemon)
        provider.out = set()
        assert (await _add(daemon, album_id, []))["started"] == [13]
        await _ended(daemon)
        assert list(daemon.service.creator.unmade(AlbumId(album_id))) == [6]
    (folder,) = root.iterdir()
    async with running(root, provider) as daemon:
        reply = await daemon.ask(
            "program_create", program=album_id, base_prompt="another"
        )
        assert reply["started"] == [14]
        await _ended(daemon)
        provider.paid = []
        await daemon.create("techno")
        await _ended(daemon)
        assert (provider.paid, len(_checksums(folder))) == ([lost], 14)


@pytest.mark.parametrize(("restarts", "number"), [(False, 6), (True, 13)])
async def test_a_track_made_by_its_prompt_alone_is_not_made_by_its_script_again(
    root: Path, *, restarts: bool, number: int
) -> None:
    lost, provider = "techno variation 6", _Provider()
    provider.out = {lost}
    async with AsyncExitStack() as stack:
        daemon = await stack.enter_async_context(running(root, provider))
        album_id = await daemon.create("techno")
        await _ended(daemon)
        if restarts:
            await stack.pop_all().aclose()
            daemon = await stack.enter_async_context(running(root, provider))
        provider.out, provider.paid = set(), []
        reply = await daemon.ask("program_create", program=album_id, base_prompt=lost)
        await _ended(daemon)
        await daemon.create("techno")
        await _ended(daemon)
        assert (reply["started"], provider.paid) == ([number], [lost])


async def test_a_second_song_follows_the_one_the_album_was_made_with(
    root: Path,
) -> None:
    provider = _Provider()
    async with running(root, provider) as daemon:
        album_id = await daemon.create_one("first song")
        await _ended(daemon)
        assert (await _add(daemon, album_id, []))["started"] == [2]
        await _ended(daemon)


def _unrecord(folder: Path, prompt: str, name: str, *, is_indexed: bool) -> str:
    """Leave the track of ``prompt`` as a daemon that stopped before recording it.

    Its audio is there as ``name``; the user has a file with its number. Return the
    name of the file.
    """
    manifest = json.loads((folder / "manifest.json").read_text())
    (part,) = [part for part in manifest["parts"] if part.get("prompt") == prompt]
    manifest["parts"].remove(part)
    (folder / "manifest.json").write_text(json.dumps(manifest))
    made = folder / str(part["file"])
    saved = made if name == "own" else made.rename(made.with_stem(f"{made.stem}-1"))
    if saved != made:
        write_mp3(made, album="Mine")
    # A file written just now is not indexed until it has lain for some seconds.
    settle(saved, age=60 if is_indexed else 0)
    return saved.name


@pytest.mark.parametrize("name", ["own", "beside the user's"])
@pytest.mark.parametrize("is_indexed", [True, False])
@pytest.mark.parametrize("program", ["Mix", None])
async def test_a_paid_track_that_was_not_recorded_is_not_paid_for_again(
    root: Path, name: str, program: str | None, *, is_indexed: bool
) -> None:
    folder, provider = root / "Mix", _Provider()
    script: dict[str, object] = {"base_prompt": "base", "variations": _VARIATIONS}
    if program:
        script["program"] = program
        _copied_in(folder, ["a.mp3", "b.mp3"])
    async with running(root, provider) as daemon:
        if program:
            await _indexed(folder, ["a.mp3", "b.mp3"])
        await daemon.ask("program_create", **script)
        await _ended(daemon)
    (folder,) = root.iterdir()
    saved = _unrecord(folder, _ALL[2], name, is_indexed=is_indexed)
    before, provider.paid = _checksums(folder), []
    async with running(root, provider) as daemon:
        if is_indexed:
            await until(lambda: saved in (folder / "manifest.json").read_text())
        reply = await daemon.ask("program_create", **script)
        await _ended(daemon)
        assert (reply["applied"], provider.paid) == (False, [])
        assert (_checksums(folder), _prompts(folder)) == (before, sorted(_ALL))
        (entry,) = [part for part in _parts(folder) if part["file"] == saved]
        assert entry["prompt"] == _ALL[2]


async def test_nothing_is_paid_for_while_the_folder_cannot_be_listed(
    root: Path,
) -> None:
    """It may hold a paid track that was not recorded."""
    provider = _Provider()
    async with running(root, provider) as daemon:
        await daemon.create("techno")
        await _ended(daemon)
    (folder,) = root.iterdir()
    _unrecord(folder, "techno variation 3", "own", is_indexed=False)
    provider.paid = []
    async with running(root, provider) as daemon:
        folder.chmod(0o300)
        try:
            reply = await daemon.ask(
                "program_create",
                style="techno",
                base_prompt="techno",
                variations=_VARIATIONS,
            )
            await _ended(daemon)
        finally:
            folder.chmod(0o755)
        assert (reply["type"], provider.paid) == ("error", [])
        assert not daemon.service.creator.making()


async def test_an_empty_album_that_cannot_be_removed_is_named_with_what_to_do(
    root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Also when only its manifest went, and when the folder can be written again."""
    provider = _Provider()
    provider.refused = {"one"}
    async with running(root, provider) as daemon:

        async def create(prompt: str) -> dict[str, object]:
            return await daemon.ask("program_create", name="Night", base_prompt=prompt)

        album_id = str((await create("one"))["album_id"])
        await _ended(daemon)
        root.chmod(0o555)
        try:
            replies = [await create("two"), await create("two")]
        finally:
            root.chmod(0o755)
        replies.append(await create("two"))
        for reply in replies:
            message = str(reply.get("message"))
            assert ("'Night'" in message, album_id in message) == (True, True), reply
            assert "music remove" in message
        assert "Permission denied" in caplog.text

        await daemon.remove(album_id)
        assert (await create("two"))["album"] == "Night"
        await _ended(daemon)
        assert len(list(root.iterdir())) == 1
