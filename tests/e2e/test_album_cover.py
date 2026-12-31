"""The cover of a playing album, read out of its MP3 file by the installed voxd.

voxd reads it for the Music window, and does so with no window open. A private
daemon has none: Lux is found through a file in the home folder, and the private
home has no such file.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from _audio_files import JPEG
from mutagen.id3 import APIC, ID3

from punt_vox.core.dirs import DEFAULT_CONFIG_DIR

from .private_vox import PrivateVox
from .test_installed_mcp import _installed_binary

pytestmark = pytest.mark.e2e

_ALBUM = "covered-tones"
_FRONT_COVER = 3  # the ID3 number for this kind of picture


@pytest.fixture
def vox() -> Iterator[PrivateVox]:
    """Run a daemon whose one album has a front cover in its one track."""
    with PrivateVox.temporary(_installed_binary()) as private:
        private.album(_ALBUM, tracks=1, seconds=60)
        track = private.home / "Music" / "vox" / _ALBUM / "01.mp3"
        tags = ID3(track)
        tags.add(APIC(mime="image/jpeg", type=_FRONT_COVER, data=JPEG))
        tags.save(track)
        private.start()
        yield private


def test_playing_an_album_saves_the_cover_in_its_file(vox: PrivateVox) -> None:
    covers = vox.home / DEFAULT_CONFIG_DIR / "cache" / "covers"
    assert list(covers.glob("*")) == []

    vox.play(_ALBUM)

    # The file is there, still empty, just before its bytes are.
    vox.wait_for(
        lambda: any(cover.stat().st_size for cover in covers.glob("*")), "the cover"
    )
    assert [cover.read_bytes() for cover in covers.glob("*")] == [JPEG]
