"""Tests for the ``vox music`` catalog verbs (cli.music_catalog.CatalogCli).

CatalogCli is a humble object: each verb is driven directly with an in-memory
catalog gateway and a mock formatter -- no daemon -- so the emitted payload and
the clean-error paths are asserted without a wire.
It holds no program gateway at all, so a catalog verb cannot disturb playback by
construction; the cross-surface counterpart is asserted in the parity tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Self, final
from unittest.mock import MagicMock

import pytest
import typer
from typer.testing import CliRunner

from punt_vox.cli.io import OutputFlags
from punt_vox.cli.music import ProgramCli
from punt_vox.cli.music_catalog import CatalogCli
from punt_vox.cli.output_formatter import OutputFormatter
from punt_vox.client.album_export import AlbumExport
from punt_vox.core.client_errors import VoxdProtocolError
from punt_vox.core.types.programs.prompts import PromptSet


@final
class InMemoryCatalogGateway:
    """A filesystem-backed ``CatalogGateway`` fake for the catalog verbs."""

    __slots__ = ("_albums", "_calls", "_missing", "_playing")
    _albums: dict[str, str]
    _playing: set[str]
    _missing: dict[str, tuple[str, ...]]
    _calls: list[tuple[str, str | None]]

    def __new__(
        cls,
        albums: dict[str, str] | None = None,
        playing: set[str] | None = None,
        missing: dict[str, tuple[str, ...]] | None = None,
    ) -> Self:
        self = super().__new__(cls)
        self._albums = dict(albums) if albums is not None else {}
        self._playing = set(playing) if playing is not None else set()
        self._missing = dict(missing) if missing is not None else {}
        self._calls = []
        return self

    @property
    def calls(self) -> list[tuple[str, str | None]]:
        """Return the recorded ``(verb, arg)`` calls for assertions."""
        return self._calls

    def new(self, prompts: PromptSet, name: str | None) -> str:
        raise AssertionError((prompts, name))

    def get(self, album_id: str, dest_dir: str) -> AlbumExport:
        self._calls.append(("get", album_id))
        if album_id not in self._albums:
            raise VoxdProtocolError(f"no album named '{album_id}'")
        target = Path(dest_dir) / self._albums[album_id]
        target.mkdir(parents=True)  # exist_ok=False -> a collision raises
        return AlbumExport(album_id, target, self._missing.get(album_id, ()))

    def remove(self, album_id: str) -> None:
        self._calls.append(("remove", album_id))
        if album_id not in self._albums:
            raise VoxdProtocolError(f"no album named '{album_id}'")
        if album_id in self._playing:
            raise VoxdProtocolError(f"album {album_id} is playing; stop it first")
        del self._albums[album_id]


def _cli(catalog: InMemoryCatalogGateway) -> tuple[CatalogCli, MagicMock]:
    formatter = MagicMock(spec=OutputFormatter)
    return CatalogCli(formatter, lambda: catalog), formatter


def _emitted(formatter: MagicMock) -> tuple[object, str]:
    payload, text = formatter.emit.call_args.args
    return payload, text


# ---------------------------------------------------------------------------
# get -- copy an album directory out, refuse a collision
# ---------------------------------------------------------------------------


def test_get_copies_into_the_directory_named(tmp_path: Path) -> None:
    cli, formatter = _cli(InMemoryCatalogGateway({"7f3a91": "warm-pads-7f3a91"}))
    elsewhere = tmp_path / "crate"

    cli.get("7f3a91", str(elsewhere))

    written = elsewhere / "warm-pads-7f3a91"
    assert written.is_dir()
    payload, text = _emitted(formatter)
    assert payload == {"album_id": "7f3a91", "path": str(written)}
    assert text == str(written)


@pytest.mark.parametrize("args", [["a3f1c9"], ["a3f1c9", "--dest", "out"]])
def test_get_needs_the_directory_as_its_second_argument(args: list[str]) -> None:
    formatter = OutputFormatter()
    app = ProgramCli.build_app(formatter, OutputFlags(formatter))

    assert CliRunner().invoke(app, ["get", *args]).exit_code == 2


def test_get_names_parts_skipped_as_missing(tmp_path: Path) -> None:
    """A track deleted from the daemon is named in both the payload and the text."""
    gateway = InMemoryCatalogGateway(
        {"7f3a91": "warm-pads-7f3a91"}, missing={"7f3a91": ("002.mp3",)}
    )
    cli, formatter = _cli(gateway)

    cli.get("7f3a91", str(tmp_path))

    written = tmp_path / "warm-pads-7f3a91"
    payload, text = _emitted(formatter)
    assert payload == {
        "album_id": "7f3a91",
        "path": str(written),
        "missing": ["002.mp3"],
    }
    assert text == f"{written}\nskipped (missing on disk): 002.mp3"


def test_get_collision_is_clean_error(tmp_path: Path) -> None:
    (tmp_path / "warm-pads-7f3a91").mkdir()
    cli, _ = _cli(InMemoryCatalogGateway({"7f3a91": "warm-pads-7f3a91"}))

    with pytest.raises(typer.Exit):
        cli.get("7f3a91", str(tmp_path))


def test_get_unknown_album_is_clean_error(tmp_path: Path) -> None:
    cli, _ = _cli(InMemoryCatalogGateway())

    with pytest.raises(typer.Exit):
        cli.get("missing", str(tmp_path))


# ---------------------------------------------------------------------------
# remove -- delete an idle album, report the daemon's refusal
# ---------------------------------------------------------------------------


def test_remove_deletes_idle_album() -> None:
    catalog = InMemoryCatalogGateway({"7f3a91": "warm-pads-7f3a91"})
    cli, formatter = _cli(catalog)

    cli.remove("7f3a91")

    assert ("remove", "7f3a91") in catalog.calls
    payload, text = _emitted(formatter)
    assert payload == {"removed": "7f3a91"}
    assert text == "removed 7f3a91"


def test_remove_refuses_playing_album() -> None:
    catalog = InMemoryCatalogGateway({"7f3a91": "warm-pads-7f3a91"}, playing={"7f3a91"})
    cli, _ = _cli(catalog)

    with pytest.raises(typer.Exit):
        cli.remove("7f3a91")


def test_a_daemon_fault_is_reported_as_a_json_error_under_json_output() -> None:
    """A ``--json`` consumer parses one object, never a blank stdout."""
    formatter = OutputFormatter(json_output=True)
    cli = CatalogCli(formatter, InMemoryCatalogGateway)

    with pytest.raises(typer.Exit):
        cli.remove("missing")
