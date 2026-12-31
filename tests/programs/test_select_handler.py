"""Tests for the ``program_play`` wire handler -- id vs. tag-query routing."""

from __future__ import annotations

import logging
from shutil import rmtree
from typing import TYPE_CHECKING, Self, cast, final

from punt_vox.daemon.programs.select_handler import PlayHandler

from .conftest import make_service, seed_album

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from starlette.websockets import WebSocket

    from punt_vox.daemon.programs.service import ProgramService


@final
class FakeWebSocket:
    """Record every ``send_json`` payload the handler emits."""

    __slots__ = ("sent",)
    sent: list[dict[str, object]]

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self.sent = []
        return self

    async def send_json(self, payload: dict[str, object]) -> None:
        self.sent.append(payload)


async def _reply(service: ProgramService, msg: dict[str, object]) -> dict[str, object]:
    ws = FakeWebSocket()
    await PlayHandler(service)(msg, cast("WebSocket", ws))
    return ws.sent[0]


class TestOneWordForAnAlbum:
    """The word ``play`` takes: an id, a name, a style or a mood, in that order."""

    @staticmethod
    async def _plays(root: Path, ref: str) -> tuple[object, object]:
        """Play *ref*; return the reply's message and how many tracks play."""
        service = make_service(root)
        reply = await _reply(service, {"id": "1", "program": ref})
        assert reply["type"] == "program_play", reply  # else nothing ever plays
        await service.run_once()
        now = service.status().now_playing
        return reply.get("message"), None if now is None else now.of

    async def test_an_id_comes_before_a_name(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, album_id="abc123", name="by-id")
        seed_album(tmp_path, 1, 2, album_id="bbbbbb", name="abc123")
        assert await self._plays(tmp_path, "abc123") == ("Playing by-id.", 1)

    async def test_a_name_comes_before_a_style(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, album_id="aaaaaa", name="trance", style="techno")
        seed_album(tmp_path, 1, 2, album_id="bbbbbb", style="trance")
        assert await self._plays(tmp_path, "trance") == ("Playing trance.", 1)

    async def test_a_style_comes_before_a_mood(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, album_id="aaaaaa", style="calm", vibe="dark")
        seed_album(tmp_path, 1, 2, album_id="bbbbbb", style="techno", vibe="calm")
        assert await self._plays(tmp_path, "calm") == ("", 1)

    async def test_a_mood_plays_every_album_that_has_it(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1, album_id="aaaaaa", style="techno", vibe="calm")
        seed_album(tmp_path, 1, 2, album_id="bbbbbb", style="trance", vibe="calm")
        assert await self._plays(tmp_path, " calm ") == ("", 3)

    async def test_an_unknown_word_is_refused(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 1)
        reply = await _reply(make_service(tmp_path), {"id": "1", "program": "!!!"})
        assert reply["type"] == "error"
        assert reply["message"] == "no program has the id, name, style or mood '!!!'"


class TestPlayHandler:
    async def test_a_mood_radio_names_the_one_style_that_plays(
        self, tmp_path: Path
    ) -> None:
        """An album with no finished track has the mood, but it does not play."""
        seed_album(tmp_path, 1, album_id="aaaaaa", style="techno", vibe="calm")
        seed_album(tmp_path, album_id="bbbbbb", style="trance", vibe="calm")
        reply = await _reply(make_service(tmp_path), {"id": "1", "program": "calm"})
        assert (reply["type"], reply.get("style")) == ("program_play", "techno")

    async def test_a_mood_radio_names_no_style_when_there_are_several(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path, 1, album_id="aaaaaa", style="techno", vibe="calm")
        seed_album(tmp_path, 1, album_id="bbbbbb", style="trance", vibe="calm")
        reply = await _reply(make_service(tmp_path), {"id": "1", "program": "calm"})
        assert reply == {
            "type": "program_play",
            "id": "1",
            "applied": True,
            "message": "",
        }

    async def test_by_tag_skips_a_deleted_album(self, tmp_path: Path) -> None:
        seed_album(tmp_path, 2, album_id="bbbbbb")
        seed_album(tmp_path, 3, album_id="cccccc", vibe="calm")
        missing = seed_album(tmp_path, 1)
        service = make_service(tmp_path)
        rmtree(tmp_path / missing)

        reply = await _reply(service, {"id": "req", "program": "techno"})

        assert reply["type"] == "program_play"
        await service.run_once()
        now = service.status().now_playing
        # The deleted album contributes nothing: only the two live tracks play.
        assert now is not None
        assert now.of == 2

    async def test_by_tags_errors_when_all_matching_albums_are_deleted(
        self, tmp_path: Path
    ) -> None:
        missing = seed_album(tmp_path, 1)
        seed_album(tmp_path, 1, style="trance", album_id="bbbbbb")
        service = make_service(tmp_path)
        rmtree(tmp_path / missing)

        reply = await _reply(service, {"id": "req", "program": "techno"})

        assert reply["type"] == "error"
        # The catalog still names the album; its tracks are gone from disk.
        assert reply["message"] == "1 album matches, but none has a finished track"

    async def test_by_id_is_a_direct_lookup(self, tmp_path: Path) -> None:
        seed_album(
            tmp_path / "programs", 1, style="trance", vibe="calm", album_id="a3f1c9"
        )
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "2", "program": "a3f1c9"})
        # A present 'program' routes to replay_album (direct lookup, not a query).
        assert reply["type"] == "program_play"
        await service.run_once()
        assert service.status().now_playing is not None

    async def test_by_id_reply_names_the_album(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, name="night-drive", album_id="a3f1c9")
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "2", "program": "a3f1c9"})
        assert reply == {
            "type": "program_play",
            "id": "2",
            "applied": True,
            "message": "Playing night-drive.",
            "style": "techno",
        }

    async def test_tag_radio_reply_carries_no_line(self, tmp_path: Path) -> None:
        seed_album(tmp_path / "programs", 1, name="night-drive", album_id="a3f1c9")
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "4", "program": "techno"})
        assert reply == {
            "type": "program_play",
            "id": "4",
            "applied": True,
            "message": "",
            "style": "techno",
        }

    async def test_by_name_positional_resolves_the_radio(self, tmp_path: Path) -> None:
        # The bare positional is id-or-name. A saved NAME resolves the radio,
        # never a hex-validation error -- the shipped ``music play <name>`` form.
        seed_album(
            tmp_path / "programs",
            1,
            2,
            style="trance",
            vibe="calm",
            name="focus-beats",
            album_id="a3f1c9",
        )
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "3", "program": "focus-beats"})
        assert reply == {
            "type": "program_play",
            "id": "3",
            "applied": True,
            "message": "Playing focus-beats.",
            "style": "trance",
        }
        await service.run_once()
        assert service.status().now_playing is not None

    async def test_nonhex_positional_is_not_a_hex_error(self, tmp_path: Path) -> None:
        # A non-hex positional naming no album falls through to the name radio and
        # reports the tag-miss -- never "must be lowercase hex" (the regression).
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "req", "program": "focus-beats"})
        assert reply["type"] == "error"
        assert "no program has the id, name, style or mood" in str(reply["message"])
        assert "hex" not in str(reply["message"])

    async def test_unknown_hex_positional_falls_through_to_name(
        self, tmp_path: Path
    ) -> None:
        # A well-formed id naming no catalogued album is not a "known id"; it falls
        # through to the name axis and reports the tag-miss, not an id-lookup error.
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "req", "program": "badbad"})
        assert reply["type"] == "error"
        assert "no program has the id, name, style or mood" in str(reply["message"])

    async def test_no_match_is_a_boundary_error(self, tmp_path: Path) -> None:
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "req", "program": "ghost"})
        assert reply["type"] == "error"
        assert "no program has the id, name, style or mood" in str(reply["message"])

    async def test_blank_album_id_is_rejected_not_union_radio(
        self, tmp_path: Path
    ) -> None:
        # A present-but-blank program ("") is malformed input, not a name. It must
        # be rejected -- NOT collapse into a blank-name query that resolves nothing
        # and unions the whole catalog into an accidental play-everything radio.
        seed_album(tmp_path / "programs", 1, style="trance", vibe="calm")
        seed_album(
            tmp_path / "programs", 1, style="ambient", vibe="dark", album_id="bbbbbb"
        )
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "b", "program": ""})
        # Rejected before any replay -- an error frame, NOT a program_play ack.
        # A blank id never reaches service.replay, so no union selection is posted.
        assert reply["type"] == "error"
        assert "program must not be blank" in str(reply["message"])

    async def test_whitespace_album_id_is_rejected_not_union_radio(
        self, tmp_path: Path
    ) -> None:
        seed_album(tmp_path / "programs", 1, style="trance", vibe="calm")
        seed_album(
            tmp_path / "programs", 1, style="ambient", vibe="dark", album_id="bbbbbb"
        )
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "w", "program": "   "})
        assert reply["type"] == "error"
        assert reply["message"] == "program must not be blank"
        assert service._channel.upcoming.is_off

    async def test_padded_name_plays_and_names_the_stored_album(
        self, tmp_path: Path
    ) -> None:
        focus = seed_album(tmp_path / "programs", 1, name="focus-beats")
        seed_album(tmp_path / "programs", 1, album_id="bbbbbb")
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "p", "program": "  focus-beats  "})
        assert reply["message"] == "Playing focus-beats."
        await service.run_once()
        assert str(service.status().name) == focus

    async def test_bare_play_repeats_an_album_played_by_name(
        self, tmp_path: Path
    ) -> None:
        focus = seed_album(tmp_path / "programs", 1, name="focus-beats")
        seed_album(tmp_path / "programs", 1, album_id="bbbbbb")
        service = make_service(tmp_path / "programs")
        await _reply(service, {"id": "1", "program": "focus-beats"})
        await service.run_once()
        reply = await _reply(service, {"id": "2"})
        assert reply["message"] == "Playing focus-beats."
        await service.run_once()
        assert str(service.status().name) == focus

    async def test_bare_play_without_history_errors_not_union_radio(
        self, tmp_path: Path
    ) -> None:
        # Absence of a program is the bare-``play`` path: it
        # repeats the last-played album, never a play-everything union radio. With
        # no album played yet it is rejected with the helpful message -- so a bare
        # play cannot silently start an arbitrary album over a fresh daemon.
        seed_album(tmp_path / "programs", 1, style="trance", vibe="calm")
        seed_album(
            tmp_path / "programs", 1, style="ambient", vibe="dark", album_id="bbbbbb"
        )
        service = make_service(tmp_path / "programs")
        reply = await _reply(service, {"id": "u"})
        assert reply["type"] == "error"
        assert "no album played yet" in str(reply["message"])

    async def test_bare_play_repeats_the_last_played_album(
        self, tmp_path: Path
    ) -> None:
        # Once an album has been played by id, a bare ``play`` (no
        # program) repeats that album -- the last-played register drives it -- and
        # names it, as the play by id did.
        seed_album(
            tmp_path / "programs", 1, style="trance", vibe="calm", album_id="a3f1c9"
        )
        service = make_service(tmp_path / "programs")
        first = await _reply(service, {"id": "1", "program": "a3f1c9"})
        reply = await _reply(service, {"id": "2"})
        assert reply == {
            "type": "program_play",
            "id": "2",
            "applied": True,
            "message": first["message"],
            "style": "trance",
        }
        assert str(first["message"]).startswith("Playing calm-trance-")
        await service.run_once()
        assert service.status().now_playing is not None

    async def test_service_os_error_is_an_operational_fault(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # The ProgramCommandHandler boundary now splits fault-vs-error via
        # WireReply.reject_or_fault: an OSError from the service is a server-side
        # operational failure audited as a fault (ERROR "operation failed"), never
        # a WARNING "rejected op" -- and it still replies a clean error frame.
        seed_album(tmp_path / "programs", 1, style="trance", vibe="calm")
        service = make_service(tmp_path / "programs")

        def disk_fault(_self: ProgramService, *_args: object) -> None:
            raise OSError("selection store fault")

        monkeypatch.setattr(type(service), "replay", disk_fault)
        ws = FakeWebSocket()
        with caplog.at_level(logging.WARNING, logger="punt_vox.daemon.wire_reply"):
            await PlayHandler(service)(
                {"id": "x", "program": "trance"}, cast("WebSocket", ws)
            )
        assert ws.sent[-1]["type"] == "error"
        assert any(
            r.levelno == logging.ERROR and "operation failed" in r.getMessage()
            for r in caplog.records
        )
        assert not any("rejected op" in r.getMessage() for r in caplog.records)
