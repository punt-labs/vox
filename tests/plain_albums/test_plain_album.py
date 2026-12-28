"""An album's name, genre, order and id, taken from its files' ID3 tags."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from punt_vox.daemon.programs.part import PartStatus
from punt_vox.daemon.programs.part_entry import PartEntry
from punt_vox.daemon.programs.plain_album import PlainAlbum
from punt_vox.daemon.programs.plain_folders import PlainFolders

from .conftest import later, write_mp3

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.album_manifest import AlbumManifest


def _manifest(root: Path, folder: str = "Mix") -> AlbumManifest:
    folders = PlainFolders(root, later)
    folders.look()
    return folders.albums[folder].manifest


def test_order_is_disc_then_track_then_file_name(root: Path) -> None:
    mix = root / "Mix"
    write_mp3(mix / "a.mp3", disc="2/2", track="1")
    write_mp3(mix / "z.mp3", disc="1/2", track="2/10")
    write_mp3(mix / "y.mp3", disc="1/2", track="10/10")
    write_mp3(mix / "untagged b.mp3")
    write_mp3(mix / "untagged a.mp3", track="side A")
    entries = _manifest(root).parts
    assert [(e.index, e.file) for e in entries] == [
        (1, "z.mp3"),
        (2, "y.mp3"),
        (3, "untagged a.mp3"),
        (4, "untagged b.mp3"),
        (5, "a.mp3"),
    ]


def test_the_length_is_measured(root: Path) -> None:
    write_mp3(root / "Mix" / "a.mp3")
    (entry,) = _manifest(root).parts
    assert entry.duration_ms == pytest.approx(200, abs=80)


@pytest.mark.parametrize(
    ("genre", "style"),
    [("Trip-Hop", "Trip-Hop"), ("17", "Rock"), ("(8)", "Jazz"), ("(8)Bebop", "Jazz")],
)
def test_a_numeric_genre_is_named(root: Path, genre: str, style: str) -> None:
    write_mp3(root / "Mix" / "a.mp3", genre=genre)
    assert _manifest(root).tags.style == style


def test_mixed_values_give_the_most_common(root: Path) -> None:
    write_mp3(root / "Mix" / "1.mp3", album="Rare", genre="Folk")
    write_mp3(root / "Mix" / "2.mp3", album="Often", genre="Soul")
    write_mp3(root / "Mix" / "3.mp3", album="Often", genre="Soul")
    write_mp3(root / "Mix" / "4.mp3")
    tags = _manifest(root).tags
    assert (tags.name, tags.style) == ("Often", "Soul")


def test_without_tags_the_folder_names_it_and_the_genre_is_empty(root: Path) -> None:
    write_mp3(root / "Ночь  Музыка" / "1.mp3")
    tags = _manifest(root, "Ночь  Музыка").tags
    assert (tags.name, tags.style) == ("Ночь Музыка", "")


def test_the_id_comes_from_the_folder_name_alone(root: Path) -> None:
    write_mp3(root / "Mix" / "1.mp3", album="Before")
    first = _manifest(root).id
    write_mp3(root / "Mix" / "1.mp3", album="After")
    assert _manifest(root).id == first == PlainAlbum.id_of("Mix")
    (root / "Mix").rename(root / "Mix 2")
    assert _manifest(root, "Mix 2").id != first


def test_an_opened_album_refuses_every_write(root: Path) -> None:
    write_mp3(root / "Mix" / "1.mp3")
    folders = PlainFolders(root, later)
    folders.look()
    store = folders.open("Mix")
    entry = PartEntry(2, "002.mp3", PartStatus.READY)
    for write in (store.prepare, lambda: store.record(entry)):
        with pytest.raises(ValueError, match="never changes it"):
            write()
    with pytest.raises(ValueError, match="never changes it"):
        store.write_target(2)
    assert [f.name for f in (root / "Mix").iterdir()] == ["1.mp3"]


def test_a_track_deleted_since_the_look_is_left_out(root: Path) -> None:
    write_mp3(root / "Mix" / "1.mp3")
    write_mp3(root / "Mix" / "2.mp3")
    folders = PlainFolders(root, later)
    folders.look()
    (root / "Mix" / "1.mp3").unlink()
    assert [(p.index, p.identity) for p in folders.open("Mix").ready_parts()] == [
        (2, "2.mp3")
    ]
    (root / "Mix" / "2.mp3").unlink()
    with pytest.raises(LookupError):
        folders.open("Mix")
