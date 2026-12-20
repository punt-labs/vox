"""Tests for the read-only music hint a vibe change returns (music_hint.py)."""

from __future__ import annotations

import inspect
import json
import re

from punt_vox.core.types.programs.control import StartRequest
from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.mode import Mode
from punt_vox.core.types.programs.status import ProgramStatus
from punt_vox.core.types.programs.status_views import NowPlaying
from punt_vox.music_hint import MusicHint
from punt_vox.server_music_tool import MusicTool


def _status(mode: Mode) -> ProgramStatus:
    """Return a status in *mode*."""
    return ProgramStatus(format=Format.PLAYLIST, mode=mode)


def _playing() -> ProgramStatus:
    """Return a status with a track playing."""
    return ProgramStatus.radio(None, NowPlaying(1, 1))


def _off() -> ProgramStatus:
    """Return the idle status (mode == off)."""
    return ProgramStatus.idle()


class TestMusicHint:
    """The hint fires only while playing and names the current style."""

    def test_no_hint_when_music_off(self) -> None:
        assert MusicHint.for_status(_off(), "relaxing", "flamenco") is None

    def test_no_hint_when_not_audible(self) -> None:
        assert MusicHint.for_status(_status(Mode.OFF), "relaxing", "flamenco") is None

    def test_hint_when_audible(self) -> None:
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None

    def test_no_hint_when_the_mode_plays_but_no_track_does(self) -> None:
        assert (
            MusicHint.for_status(_status(Mode.PLAYING), "relaxing", "flamenco") is None
        )

    def test_directive_creates_and_never_switches(self) -> None:
        # A mood change is a new creation; the current album keeps playing.
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None
        assert "the current album keeps playing" in hint.directive

    def test_directive_plays_the_new_album_once_a_track_is_finished(self) -> None:
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None
        assert 'music(subcommand="play", album_id=<its id>)' in hint.directive

    def test_hint_when_playing_names_style_and_mood(self) -> None:
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None
        assert 'style="flamenco"' in hint.directive
        assert '"flamenco" x "relaxing"' in hint.directive
        assert hint.directive.endswith("Do it now.")

    def test_directive_example_is_unambiguous_and_executable(self) -> None:
        # The agent executes the rendered call, so the example must be accurate:
        # subcommand is a quoted string and variations reads as 12 authored
        # prompts, never a one-element list holding the integer 12.
        styled = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert styled is not None
        assert 'subcommand="on"' in styled.directive
        assert "variations=[12]" not in styled.directive
        assert "variations=[<12 genre-mood prompts>]" in styled.directive
        assert 'style="flamenco"' in styled.directive

    def test_directive_names_only_parameters_the_music_tool_takes(self) -> None:
        # The agent copies the rendered call verbatim, so every keyword in it must
        # be a parameter of the tool it names, or the call fails validation.
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None
        call = re.search(r"music\((.*)\)", hint.directive)
        assert call is not None
        keywords = re.findall(r"(\w+)=", call.group(1))
        parameters = set(inspect.signature(MusicTool.dispatch).parameters) - {"self"}
        assert keywords
        assert set(keywords) <= parameters
        assert keywords[0] == "subcommand"

    def test_directive_call_passes_the_new_mood_as_vibe(self) -> None:
        # The album's mood is only the vibe passed with on; a call without it
        # makes an album with no mood, tagged and named by style alone.
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None
        call = re.search(r"music\(subcommand=\"on\"(.*?)\)", hint.directive)
        assert call is not None
        assert 'vibe="relaxing"' in call.group(1)

    def test_directive_asks_for_a_short_vibe_when_the_mood_is_long(self) -> None:
        # A narrative mood is not a tag: the agent reduces it to one or two words.
        mood = "two clean rounds after the wintery holiday"
        hint = MusicHint.for_status(_playing(), mood, "flamenco")
        assert hint is not None
        call = re.search(r"music\(subcommand=\"on\"(.*?)\)", hint.directive)
        assert call is not None
        assert 'vibe="<the new mood in one or two words>"' in call.group(1)
        assert f'vibe="{mood}"' not in hint.directive

    def test_long_mood_placeholder_is_the_one_music_on_refuses(self) -> None:
        # Copied literally, the placeholder must fail ``music on`` visibly,
        # never become the album's tag and name.
        hint = MusicHint.for_status(_playing(), "a long narrative mood", "flamenco")
        assert hint is not None
        assert f"vibe={json.dumps(StartRequest.VIBE_PLACEHOLDER)}" in hint.directive

    def test_blank_mood_is_a_cleared_mood(self) -> None:
        # Zero words must not pass as a short tag and render vibe="".
        for blank in ("", "  "):
            hint = MusicHint.for_status(_playing(), blank, "flamenco")
            assert hint is not None
            call = re.search(r"music\(subcommand=\"on\"(.*?)\)", hint.directive)
            assert call is not None
            assert "vibe=" not in call.group(1), blank
            assert '"flamenco" x "the current session mood"' in hint.directive

    def test_cleared_mood_omits_vibe_from_the_call(self) -> None:
        # No mood to tag with: the call makes a style-only album, which the
        # ``music on`` reply's note explains -- never a placeholder to copy.
        hint = MusicHint.for_status(_playing(), None, "flamenco")
        assert hint is not None
        call = re.search(r"music\(subcommand=\"on\"(.*?)\)", hint.directive)
        assert call is not None
        assert "vibe=" not in call.group(1)
        assert 'style="flamenco"' in call.group(1)
        assert "base_prompt=..." in call.group(1)

    def test_directive_escapes_double_quote_in_style(self) -> None:
        # A style carrying a double quote must render as an escaped literal in
        # EVERY part of the directive -- the "Music is playing (style=...)" prose,
        # the "style x mood" line, and the example call -- so no raw unescaped
        # occurrence can leave a syntactically ambiguous example, wherever it sits.
        hint = MusicHint.for_status(_playing(), "relaxing", 'jazz"fusion')
        assert hint is not None
        assert r'style="jazz\"fusion"' in hint.directive
        assert 'style="jazz"fusion"' not in hint.directive
        assert 'jazz"fusion' not in hint.directive

    def test_directive_escapes_backslash_in_style(self) -> None:
        # A backslash must be doubled so the rendered literal is valid Python and
        # introduces no stray escape sequence in the example call.
        hint = MusicHint.for_status(_playing(), "relaxing", "prog\\rock")
        assert hint is not None
        assert r'style="prog\\rock"' in hint.directive
        assert r'style="prog\rock"' not in hint.directive

    def test_music_state_is_observable(self) -> None:
        hint = MusicHint.for_status(_playing(), "relaxing", "flamenco")
        assert hint is not None
        assert hint.music_state() == {"playing": True, "style": "flamenco"}

    def test_style_property(self) -> None:
        hint = MusicHint.for_status(_playing(), "x", "techno")
        assert hint is not None
        assert hint.style == "techno"

    def test_cleared_mood_uses_placeholder(self) -> None:
        hint = MusicHint.for_status(_playing(), None, "flamenco")
        assert hint is not None
        assert "the current session mood" in hint.directive

    def test_no_hint_when_style_unknown(self) -> None:
        # A known genre is what a re-pool preserves. With no style to name, a
        # directive would let the daemon default to ambient and silently switch
        # genres -- so no hint fires. The mood still updates; music keeps playing.
        assert MusicHint.for_status(_playing(), "relaxing", None) is None
