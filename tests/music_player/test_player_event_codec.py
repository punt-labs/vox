"""Tests for PlayerEventCodec: decode, and the anchor-name -> album-id resolution.

The offline substitute for a live click: a synthesized ``music.play`` (a row
selection, its anchor the clicked album's name) or a ``music.control`` decodes into a
typed event, resolving the play anchor against the catalog since voxd owns the
name-to-id mapping. Each decoded event maps to exactly one daemon transition (the Z
model's total ``dispatch``, invariant V), exercised without a running luxd.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, final

import pytest
from _playback_doubles import UnusedPlaybackControls

from punt_vox.daemon.music_player.player_event_codec import (
    AnchorUnresolvedError,
    PlayerEventCodec,
)
from punt_vox.daemon.music_player.player_events import (
    Next,
    Pause,
    PlayAlbum,
    PlayTrack,
    Prev,
    Resume,
)
from punt_vox.daemon.music_player.wire import MusicTab, TrackRow
from punt_vox.daemon.programs.album_id import AlbumId

if TYPE_CHECKING:
    from collections.abc import Callable

    from punt_vox.daemon.music_player.player_events import PlayerEvent
    from punt_vox.daemon.programs.catalog import Album

    type AlbumFactory = Callable[..., Album]


@final
class _FakeCommands(UnusedPlaybackControls):
    """A PlayerCommands double recording each command the events apply."""

    def __init__(self) -> None:
        self.played: list[AlbumId] = []
        self.pauses = 0

    def replay_album(self, album_id: AlbumId, track: object = None) -> None:
        self.played.append(album_id)

    def advance(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def prev(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError

    def pause(self) -> bool:
        self.pauses += 1
        return True

    def resume(self) -> bool:  # pragma: no cover - unused here
        raise NotImplementedError


def test_decode_play_resolves_the_anchor_name_to_the_album_id(
    album_of: AlbumFactory,
) -> None:
    # The anchor is the clicked row's Album cell -- the display name; the codec
    # resolves it to the album's id against the fresh catalog.
    album = album_of("aa11bb", name="Techno Mix")
    event = PlayerEventCodec((album,)).decode("music.play", {"anchor": "Techno Mix"})
    assert event == PlayAlbum(AlbumId("aa11bb"))


def test_decode_play_resolves_an_unnamed_albums_fallback(
    album_of: AlbumFactory,
) -> None:
    # An unnamed album titles as "Album"; sole in the catalog, that cell resolves.
    album = album_of("aa11bb", name=None)
    event = PlayerEventCodec((album,)).decode("music.play", {"anchor": "Album"})
    assert event == PlayAlbum(AlbumId("aa11bb"))


def test_decode_play_tolerates_extra_payload_keys(album_of: AlbumFactory) -> None:
    # lux carries siblings of ``anchor`` (row_ids, and shapes still settling in
    # lux-r4pp); the codec reads only ``anchor`` and ignores the rest.
    album = album_of("aa11bb", name="Techno Mix")
    payload = {"anchor": "Techno Mix", "row_ids": ["Techno Mix"], "kind": "sel"}
    event = PlayerEventCodec((album,)).decode("music.play", payload)
    assert event == PlayAlbum(AlbumId("aa11bb"))


def test_decode_empty_play_payload_is_inert(album_of: AlbumFactory) -> None:
    # Until the lux publish-payload passthrough lands (lux-r4pp) the click carries no
    # anchor; the codec raises so the boundary drops it -- the click is inert, never
    # a silent wrong-album play.
    album = album_of("aa11bb", name="Techno Mix")
    with pytest.raises(ValueError, match="carries no 'anchor'"):
        PlayerEventCodec((album,)).decode("music.play", {})


def test_decode_rejects_a_non_string_anchor(album_of: AlbumFactory) -> None:
    album = album_of("aa11bb", name="Techno Mix")
    with pytest.raises(ValueError, match="carries no 'anchor'"):
        PlayerEventCodec((album,)).decode("music.play", {"anchor": 123})


def test_decode_rejects_an_anchor_naming_no_album(album_of: AlbumFactory) -> None:
    # A well-formed anchor naming no album raises the dedicated
    # ``AnchorUnresolvedError`` (a ``ValueError`` subclass), so the boundary can
    # surface a transient warning rather than the silent drop malformed frames get.
    album = album_of("aa11bb", name="Techno Mix")
    with pytest.raises(AnchorUnresolvedError) as info:
        PlayerEventCodec((album,)).decode("music.play", {"anchor": "Ghost Album"})
    assert info.value.anchor == "Ghost Album"


def test_decode_resolves_only_against_the_catalog_it_holds(
    album_of: AlbumFactory,
) -> None:
    # Each receive builds a codec over the catalog of that moment; an album
    # outside the held snapshot does not resolve, even if it exists elsewhere.
    held = PlayerEventCodec((album_of("aa11bb", name="Techno Mix"),))
    other = PlayerEventCodec((album_of("cc22dd", name="Ambient"),))
    assert other.decode("music.play", {"anchor": "Ambient"}) == PlayAlbum(
        AlbumId("cc22dd")
    )
    with pytest.raises(AnchorUnresolvedError):
        held.decode("music.play", {"anchor": "Ambient"})


def test_anchor_unresolved_error_str_carries_the_descriptive_message() -> None:
    # BaseException.__init__ would otherwise overwrite .args and collapse str(exc)
    # to the bare anchor; __str__ composes the descriptive message from _anchor.
    exc = AnchorUnresolvedError("Ghost Album")
    assert str(exc) == "music.play anchor 'Ghost Album' names no catalogued album"
    assert exc.anchor == "Ghost Album"
    assert exc.args == ("Ghost Album",)  # anchor preserved for pickling/reflection


def test_decode_rejects_an_unknown_topic() -> None:
    with pytest.raises(ValueError, match="unknown music topic"):
        PlayerEventCodec(()).decode("music.bogus", {})


@pytest.mark.parametrize(
    ("control", "event"),
    [("prev", Prev()), ("next", Next()), ("pause", Pause()), ("resume", Resume())],
)
def test_a_clicked_control_names_its_event(control: str, event: PlayerEvent) -> None:
    decoded = PlayerEventCodec(()).decode("music.control", {"value": control})
    assert decoded == event


@pytest.mark.parametrize("payload", [{}, {"value": "stop"}, {"value": ["prev"]}])
def test_a_click_that_names_no_control_is_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="names no control"):
        PlayerEventCodec(()).decode("music.control", payload)


def test_a_track_click_names_the_track_even_without_its_album() -> None:
    row = TrackRow(AlbumId("aa11bb"), "002.mp3")
    decoded = PlayerEventCodec(()).decode("music.track", {"anchor": row.key(2, 9)})
    assert decoded == PlayTrack(row)


@pytest.mark.parametrize(
    "key",
    ["", "2", "2\r##", "\r##", "2\r##9/aa11bb", "2\r##9/a/b/c", "2\r##9//a", None],
)
def test_a_track_click_with_a_key_of_no_row_is_rejected(key: str | None) -> None:
    with pytest.raises(ValueError, match=r"."):
        PlayerEventCodec(()).decode("music.track", {"anchor": key})


def test_a_tab_report_names_the_clicked_tab() -> None:
    assert PlayerEventCodec.tab({"tab_id": "music", "value": 0}) is MusicTab.MUSIC


@pytest.mark.parametrize("payload", [{}, {"tab_id": "books"}, {"tab_id": ["music"]}])
def test_a_report_of_no_tab_of_ours_is_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="not a valid MusicTab"):
        PlayerEventCodec.tab(payload)


def test_a_decoded_event_dispatches_to_a_single_transition(
    album_of: AlbumFactory,
) -> None:
    # Invariant V: each decoded event maps to exactly one playback transition.
    album = album_of("aa11bb", name="Techno Mix")
    service = _FakeCommands()
    events: list[PlayerEvent] = [
        PlayerEventCodec((album,)).decode("music.play", {"anchor": "Techno Mix"}),
        PlayerEventCodec(()).decode("music.control", {"value": "pause"}),
    ]
    for event in events:
        event.apply(service)
    assert service.played == [AlbumId("aa11bb")]
    assert service.pauses == 1
