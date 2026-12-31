"""Behavioral tests for the plugin/hooks/suppress-output.sh PostToolUse hook.

The hook drives the two-channel display: ``updatedMCPToolOutput`` (the panel
line the user sees) and ``additionalContext`` (text injected back into the
agent). The invariant under test is which tools stay silent.

Silence is decided per action by whether the flow driving it wants the panel as
the whole response. Only the music playback controls and vibe qualify: on
success ``music`` with ``subcommand`` ``stop``/``play``/``next`` and the other
transport steps, and ``vibe``, put a terminal stop-narration directive in
``additionalContext`` instead of the result JSON. Every other action keeps its
RESULT so the flow that needs it can reply — ``music on`` plays nothing and
returns the tracks it started, the ``rec`` verbs and the ``music``
catalog/list/status subcommands return ids, paths, bytes, and playback state
the agent addresses later, ``unmute``
drives ``/vox model|provider``, ``speak`` drives ``/mute``, ``notify`` drives
``/vox c``, and the query subcommands report data. On any tool error the failure
must still reach ``additionalContext``.

Driven as a subprocess against the real script — the interface is the
contract, so we exercise the shell, not a reimplementation of it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from _host_tools import BASH

_HOOK = (
    Path(__file__).resolve().parent.parent / "plugin" / "hooks" / "suppress-output.sh"
)

# A distinctive slice of STOP_NARRATION — stable enough to assert on without
# pinning the whole sentence.
_STOP_MARK = "reply with no text, no summary, no narration. Stop."

# What the two mode tools answer.
_NOTIFY_ALL: dict[str, object] = {
    "notify": {"notify": "c"},
    "message": "♪ Notify: Continuous",
}
_VOICE_OFF: dict[str, object] = {
    "speak": "n",
    "message": "♪ Voice: Off (chimes still play)",
}

pytestmark = [
    pytest.mark.subprocess,
    pytest.mark.skipif(
        shutil.which("jq") is None, reason="suppress-output.sh requires jq"
    ),
]


def _run_hook(
    tool: str, result: object, *, subcommand: str | None = None
) -> dict[str, str]:
    """Run the hook for ``tool`` with ``result`` as the tool response.

    ``result`` is wrapped the way FastMCP delivers a string return: a
    single-element content array whose ``text`` is the JSON payload. The single
    ``music`` tool routes on ``subcommand`` (its first input argument), so pass
    it to drive a specific music panel form. Returns the parsed
    ``hookSpecificOutput`` mapping. Raises if the hook exits non-zero or emits
    no output.
    """
    return _invoke(tool, json.dumps(result), subcommand=subcommand)


def _run_hook_raw(tool: str, text: str) -> dict[str, str]:
    """Run the hook with a raw, non-JSON ``text`` as the tool response.

    FastMCP surfaces an uncaught tool exception as a bare content string
    (e.g. "Error executing tool music: KeyError: 'style'"), not our
    ``{"error": ...}`` contract. This drives that path.
    """
    return _invoke(tool, text)


def _invoke(
    tool: str,
    text: str,
    *,
    subcommand: str | None = None,
    tool_input: dict[str, object] | None = None,
) -> dict[str, str]:
    """Run the hook for ``tool`` with ``text`` as the response content.

    Returns the parsed ``hookSpecificOutput`` mapping. Raises if the hook
    exits non-zero or emits no output.
    """
    payload: dict[str, object] = {
        "tool_name": f"mcp__plugin_vox_mic__{tool}",
        "tool_response": [{"type": "text", "text": text}],
    }
    if subcommand is not None:
        payload["tool_input"] = {"subcommand": subcommand}
    if tool_input is not None:
        payload["tool_input"] = tool_input
    proc = subprocess.run(
        [BASH, str(_HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(proc.stdout)
    output = parsed["hookSpecificOutput"]
    assert isinstance(output, dict)
    return {str(k): str(v) for k, v in output.items()}


class TestSilentToolsStopNarration:
    """Music-control and vibe success replace the result JSON with the directive.

    These are the only tools every slash-command flow drives silently, so the
    panel line is the whole response and the payload must not leak.
    """

    def test_vibe_context_is_the_directive_not_json(self) -> None:
        # Music off (no music_hint): the vibe change is silent.
        out = _run_hook("vibe", {"vibe": {"vibe": "focused", "vibe_tags": "[calm]"}})
        assert _STOP_MARK in out["additionalContext"]
        # The raw result must NOT leak — no data for the agent to narrate.
        assert "vibe_tags" not in out["additionalContext"]
        assert "focused" not in out["additionalContext"]
        # The panel line is untouched.
        assert out["updatedMCPToolOutput"] == "♪ vibe shifted to [calm]"


class TestVibeMusicHint:
    """A vibe change while music plays must deliver the music directive.

    ``vibe`` returns a ``music_hint`` — an imperative "author 12 prompts, call
    music(on), then play the new album" instruction — whenever music is
    playing. ``vibe`` is in the STOP_NARRATION silent set, so without this
    branch the directive is swallowed and no album is made. When a hint is
    present it REPLACES the stop directive; when music is off (no hint) the
    vibe change stays silent.
    """

    def test_music_hint_replaces_stop_narration(self) -> None:
        hint = (
            "Music is playing (style=trance). Author 12 rich trance x focused "
            'prompts and call music(subcommand="on", style="trance", base_prompt=..., '
            "variations=[<12 genre-mood prompts>]). Do it now."
        )
        out = _run_hook(
            "vibe",
            {
                "vibe": {"vibe": "focused", "vibe_tags": "[calm]"},
                "music": {"playing": True, "style": "trance"},
                "music_hint": hint,
            },
        )
        # The imperative directive reaches the agent verbatim…
        assert out["additionalContext"] == hint
        # …and the stop-narration directive is gone — the hint is the action.
        assert _STOP_MARK not in out["additionalContext"]
        # The panel line is the vibe phrase, unchanged.
        assert out["updatedMCPToolOutput"] == "♪ vibe shifted to [calm]"

    def test_no_music_hint_keeps_stop_narration(self) -> None:
        # Music off: the reply has no music_hint, so the vibe change is silent.
        out = _run_hook("vibe", {"vibe": {"vibe": "focused", "vibe_tags": "[calm]"}})
        assert _STOP_MARK in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ vibe shifted to [calm]"

    def test_music_on_panel_is_the_message(self) -> None:
        out = _run_hook(
            "music",
            {"message": "♪ recording a trance album", "applied": True, "started": [1]},
            subcommand="on",
        )
        assert out["updatedMCPToolOutput"] == "♪ recording a trance album"

    def test_music_on_hands_the_agent_the_started_tracks(self) -> None:
        # ``on`` plays nothing: the agent must tell the user and later play the
        # album, so it gets the reply, never the stay-silent directive.
        result = {"message": "♪ recording an album", "applied": True, "started": [1]}
        out = _run_hook("music", result, subcommand="on")
        assert _STOP_MARK not in out["additionalContext"]
        assert json.loads(out["additionalContext"])["started"] == [1]

    def test_music_on_with_nothing_to_make_reaches_the_agent(self) -> None:
        reason = "♪ no tracks to make: mix has 12 finished and 0 failed tracks"
        result = {"message": reason, "applied": False, "started": []}
        out = _run_hook("music", result, subcommand="on")
        assert (
            out["updatedMCPToolOutput"],
            _STOP_MARK in out["additionalContext"],
        ) == (
            reason,
            False,
        )

    def test_music_play_warning_reaches_the_panel_and_the_agent(self) -> None:
        # A replay whose genre lookup failed still applied, but its reply warns
        # that no vibe hint will follow. The stop directive would swallow that,
        # so the panel shows it and the agent gets the full RESULT instead.
        warning = "genre lookup failed; vibe hint suppressed"
        result = {"message": "♪ spinning flamenco", "applied": True, "warning": warning}
        out = _run_hook("music", result, subcommand="play")
        assert out["updatedMCPToolOutput"] == f"♪ spinning flamenco ({warning})"
        assert warning in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]

    def test_music_play_multiline_warning_panel_takes_first_line(self) -> None:
        result = {
            "message": "♪ spinning flamenco",
            "applied": True,
            "warning": "genre lookup failed\nsecond line",
        }
        out = _run_hook("music", result, subcommand="play")
        assert (
            out["updatedMCPToolOutput"] == "♪ spinning flamenco (genre lookup failed)"
        )
        assert "second line" in out["additionalContext"]

    def test_music_off_panel_is_the_message(self) -> None:
        out = _run_hook("music", {"message": "♪ Music off.", "applied": True})
        assert _STOP_MARK in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ Music off."

    def test_music_multiline_message_panel_takes_first_line(self) -> None:
        out = _run_hook(
            "music",
            {"message": "♪ Music on — generating...\nsecond line", "applied": True},
        )
        assert _STOP_MARK in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ Music on — generating..."

    def test_music_play_panel_is_the_message(self) -> None:
        # music play returns {"message", "applied"} — no "name" field.
        out = _run_hook(
            "music",
            {"message": "♪ Playing selection.", "applied": True},
            subcommand="play",
        )
        assert _STOP_MARK in out["additionalContext"]
        assert "applied" not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ Playing selection."

    def test_music_next_context_is_the_directive(self) -> None:
        out = _run_hook(
            "music",
            {"message": "♪ Skipping — generating next track...", "applied": True},
            subcommand="next",
        )
        assert _STOP_MARK in out["additionalContext"]
        assert "applied" not in out["additionalContext"]
        # The panel keeps the tool's own message line.
        assert out["updatedMCPToolOutput"] == "♪ Skipping — generating next track..."

    @pytest.mark.parametrize("subcommand", ["back", "forward"])
    def test_a_skip_in_the_track_is_the_directive(self, subcommand: str) -> None:
        out = _run_hook(
            "music", {"message": "♪ Skipped.", "applied": True}, subcommand=subcommand
        )
        assert _STOP_MARK in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ Skipped."


class TestRecMusicCatalogVerbs:
    """The rec_* and music-catalog verbs get purpose-built panel phrasing.

    Each has its own result shape (a list for ``rec_new``; an object keyed by
    ``recordings``/``played``/``base64``/``album_id``/etc. for the rest), and
    each keeps its payload in ``additionalContext`` so the agent can address the
    result later. The panel line is a compact summary — and for ``rec_get`` it
    names the id and size only, NEVER the base64 blob, so the compact channel is
    not flooded with an inline recording.
    """

    def test_rec_new_panel_counts_tracks_and_keeps_ids(self) -> None:
        out = _run_hook(
            "rec",
            [{"id": "abc123.mp3", "bytes": 10, "cached": False}],
            subcommand="new",
        )
        assert "abc123.mp3" in out["additionalContext"]  # ids reach the agent
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"].startswith("♪")
        assert "1" in out["updatedMCPToolOutput"]  # one track

    def test_rec_list_panel_counts_recordings(self) -> None:
        out = _run_hook(
            "rec", {"recordings": [{"id": "a.mp3", "bytes": 3}]}, subcommand="list"
        )
        assert "a.mp3" in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ 1 recording(s) in the store"

    def test_rec_play_panel_names_ref(self) -> None:
        out = _run_hook("rec", {"played": "take-1.mp3"}, subcommand="play")
        assert "take-1.mp3" in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ playing take-1.mp3"

    def test_rec_get_keeps_base64_in_context_not_panel(self) -> None:
        # HIGH regression: the blob is the agent's payload (additionalContext),
        # but must NEVER be dumped into the compact panel line.
        blob = "QUJDREVGR0hJSktMTU5PUA=="
        out = _run_hook(
            "rec", {"id": "clip.mp3", "bytes": 16, "base64": blob}, subcommand="get"
        )
        assert blob in out["additionalContext"]
        assert blob not in out["updatedMCPToolOutput"]
        assert out["updatedMCPToolOutput"] == "♪ fetched clip.mp3 (16 bytes)"

    def test_rec_remove_panel_names_ref(self) -> None:
        out = _run_hook("rec", {"removed": "old.mp3"}, subcommand="remove")
        assert "old.mp3" in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ removed old.mp3"

    def test_music_new_panel_names_album(self) -> None:
        out = _run_hook("music", {"album_id": "7f3a91"}, subcommand="new")
        assert "7f3a91" in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ generated album 7f3a91"

    def test_music_get_panel_names_album_keeps_path(self) -> None:
        out = _run_hook(
            "music",
            {"album_id": "7f3a91", "path": "/dest/warm-7f3a91"},
            subcommand="get",
        )
        assert "/dest/warm-7f3a91" in out["additionalContext"]  # the path reaches back
        assert out["updatedMCPToolOutput"] == "♪ exported 7f3a91"

    def test_music_get_panel_counts_skipped_missing_parts(self) -> None:
        out = _run_hook(
            "music",
            {
                "album_id": "7f3a91",
                "path": "/dest/warm-7f3a91",
                "missing": ["002.mp3", "004.mp3"],
            },
            subcommand="get",
        )
        assert "002.mp3" in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ exported 7f3a91 (skipped 2 missing)"

    def test_music_get_many_skipped_parts_fit_the_panel(self) -> None:
        result = {
            "album_id": "7f3a91",
            "path": "/dest/warm-7f3a91",
            "missing": [f"{part:03}.mp3" for part in range(2, 13)],
        }
        out = _run_hook("music", result, subcommand="get")
        summary = out["updatedMCPToolOutput"]
        assert len(summary) <= 80
        assert summary == "♪ exported 7f3a91 (skipped 11 missing)"
        assert json.loads(out["additionalContext"]) == result

    def test_music_remove_panel_names_album(self) -> None:
        out = _run_hook("music", {"removed": "7f3a91"}, subcommand="remove")
        assert out["updatedMCPToolOutput"] == "♪ removed album 7f3a91"

    def test_rec_get_not_found_error_reaches_context(self) -> None:
        # On failure the verbs return {"error":...}; the error guard surfaces it.
        detail = "no recording named 'missing.mp3'"
        out = _run_hook("rec", {"error": detail}, subcommand="get")
        assert "missing.mp3" in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == f"♪ error: {detail}"


class TestReplyToolsKeepData:
    """Tools whose slash-command flows need an agent reply keep the JSON.

    unmute drives ``/vox model|provider`` ("Switched … to X"), speak drives
    ``/mute`` (a phrase reply), and notify drives ``/vox c`` (lists featured
    voices).
    """

    def test_unmute_payload_reaches_context(self) -> None:
        # MED regression: /vox model|provider derive their confirmation text
        # from the payload.
        out = _run_hook("unmute", [{"voice": "Matilda", "model": "eleven_v3"}])
        assert "eleven_v3" in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"].startswith("♪")

    def test_speak_payload_reaches_context(self) -> None:
        out = _run_hook("speak", _VOICE_OFF)
        assert '"speak"' in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == _VOICE_OFF["message"]

    def test_notify_payload_reaches_context(self) -> None:
        out = _run_hook("notify", _NOTIFY_ALL)
        assert '"notify"' in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ Notify: Continuous"

    @pytest.mark.parametrize(
        ("subcommand", "message"),
        [
            ("shuffle", "♪ Shuffle: On"),
            ("repeat", "♪ Repeat: Off"),
            ("speed", "♪ Speed: 1.25x"),
        ],
    )
    def test_music_setting_reaches_context(self, subcommand: str, message: str) -> None:
        # Without a value these three are questions, so the agent must answer.
        reply = {"message": message, "shuffle": True, "repeat": False, "speed": 1.25}
        out = _run_hook("music", reply, subcommand=subcommand)
        assert json.loads(out["additionalContext"]) == reply
        assert out["updatedMCPToolOutput"] == message

    def test_a_music_setting_that_was_not_saved_shows_its_warning(self) -> None:
        reply = {"message": "♪ Shuffle: On", "warning": "a restart may undo it"}
        out = _run_hook("music", reply, subcommand="shuffle")
        assert out["updatedMCPToolOutput"] == (
            "♪ Shuffle: On\n  warning: a restart may undo it"
        )
        assert json.loads(out["additionalContext"]) == reply


class TestQueryToolsKeepData:
    """A query-tool success keeps the JSON so the agent can report it."""

    def test_status_context_carries_the_data(self) -> None:
        out = _run_hook("status", {"voice": "Matilda", "notify": "y"})
        assert "Matilda" in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ Matilda · Notify: On"

    def test_music_status_context_carries_the_data(self) -> None:
        """``status`` is a query verb and must not fall through the control catch-all.

        Every unlisted subcommand takes the ``*`` branch, which swaps the payload
        for the stop-narration directive -- correct for a fire-and-forget control
        action, exactly wrong for a verb whose whole purpose is to hand the agent
        the program state to report.
        """
        out = _run_hook(
            "music",
            {
                "message": "♪ focus-beats [music] — playing 2 of 5 (playing_rotating)",
                "program": {"mode": "playing_rotating", "name": "focus-beats"},
                "music_mode": "on",
            },
            subcommand="status",
        )
        assert "playing_rotating" in out["additionalContext"]
        assert "music_mode" in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert (
            out["updatedMCPToolOutput"]
            == "♪ focus-beats [music] — playing 2 of 5 (playing_rotating)"
        )

    def test_music_status_panel_takes_only_the_first_line(self) -> None:
        # A failing part adds lines to the summary; the compact channel takes one.
        head = "♪ focus-beats [music] — stopped (failed)"
        out = _run_hook(
            "music",
            {
                "message": f"{head}\n  error: bad_prompt",
                "program": {"mode": "failed"},
                "music_mode": "on",
            },
            subcommand="status",
        )
        assert out["updatedMCPToolOutput"] == head
        assert "bad_prompt" in out["additionalContext"]

    def test_music_list_context_carries_the_data(self) -> None:
        # music list returns {"message", "programs"} — the panel counts programs.
        out = _run_hook(
            "music",
            {
                "message": "♪ 1 saved album(s):",
                "programs": [{"id": "a1", "name": "focus-beats"}],
            },
            subcommand="list",
        )
        assert "focus-beats" in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert "1 album(s)" in out["updatedMCPToolOutput"]


class TestErrorGuardPreserved:
    """On any tool error the failure still reaches additionalContext."""

    def test_control_error_reaches_context(self) -> None:
        out = _run_hook("music", {"error": "voxd unreachable"})
        assert "voxd unreachable" in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == "♪ error: voxd unreachable"

    def test_uncaught_exception_string_reaches_context(self) -> None:
        # FastMCP surfaces an uncaught tool exception as a bare, non-JSON
        # string. It matches neither the {"error":...} contract nor a success
        # object/array, so without the bare-string guard it would fall through
        # to a success branch and be overwritten by the stop-directive.
        msg = "Error executing tool music: KeyError: 'style'"
        out = _run_hook_raw("music", msg)
        assert msg in out["additionalContext"]
        assert _STOP_MARK not in out["additionalContext"]
        assert out["updatedMCPToolOutput"] == f"♪ error: {msg}"

    def test_a_rejected_argument_shows_the_first_line_of_its_text(self) -> None:
        msg = (
            "Error executing tool notify: 1 validation error for notifyArguments\n"
            "mode\n  Input should be 'y', 'n' or 'c'"
        )
        out = _run_hook_raw("notify", msg)
        first = msg.splitlines()[0]
        assert out["updatedMCPToolOutput"] == f"♪ error: {first}"
        assert out["additionalContext"] == msg


_WARNING = (
    "vox.local.md left trackable: git check-ignore failed in /repo: "
    'fatal: not a git repository "quoted"'
)


class TestWarningReachesBothChannels:
    """A reply's ``warning`` is shown in the panel and handed to the agent.

    The settings tools add ``warning`` when a write succeeded (or failed) but
    left something the user must act on. A fixed panel line or the
    stop-narration directive would drop it, so the user never learns of it.
    """

    @pytest.mark.parametrize(
        ("tool", "payload", "line"),
        [
            ("vibe", {"vibe": {"vibe": "calm"}}, "♪ mood: calm"),
            ("notify", _NOTIFY_ALL, "♪ Notify: Continuous"),
            ("speak", _VOICE_OFF, "♪ Voice: Off (chimes still play)"),
        ],
    )
    def test_panel_and_context_carry_the_warning(
        self, tool: str, payload: dict[str, object], line: str
    ) -> None:
        out = _run_hook(tool, payload | {"warning": _WARNING})
        assert out["updatedMCPToolOutput"] == f"{line}\n  warning: {_WARNING}"
        assert json.loads(out["additionalContext"])["warning"] == _WARNING
        assert _STOP_MARK not in out["additionalContext"]

    @pytest.mark.parametrize(
        ("tool", "payload", "line"),
        [
            ("vibe", {"vibe": {"vibe": "calm"}}, "♪ mood: calm"),
            ("notify", _NOTIFY_ALL, "♪ Notify: Continuous"),
            ("speak", _VOICE_OFF, "♪ Voice: Off (chimes still play)"),
        ],
    )
    def test_no_warning_renders_one_line(
        self, tool: str, payload: dict[str, object], line: str
    ) -> None:
        out = _run_hook(tool, payload)
        assert out["updatedMCPToolOutput"] == line
        assert "warning" not in out["additionalContext"]

    def test_vibe_without_warning_stays_silent(self) -> None:
        out = _run_hook("vibe", {"vibe": {"vibe": "calm"}})
        assert _STOP_MARK in out["additionalContext"]

    def test_vibe_music_hint_and_warning_both_reach_context(self) -> None:
        hint = "Music is playing. Author 12 fresh prompts and re-pool."
        out = _run_hook(
            "vibe",
            {"vibe": {"vibe": "calm"}, "music_hint": hint, "warning": _WARNING},
        )
        assert out["updatedMCPToolOutput"] == f"♪ mood: calm\n  warning: {_WARNING}"
        assert out["additionalContext"] == f"{hint}\n\nwarning: {_WARNING}"

    @pytest.mark.parametrize("tool", ["vibe", "notify", "speak", "model"])
    def test_error_reply_keeps_its_warning(self, tool: str) -> None:
        out = _run_hook(tool, {"error": "disk full", "warning": _WARNING})
        assert (
            out["updatedMCPToolOutput"] == f"♪ error: disk full\n  warning: {_WARNING}"
        )
        context = json.loads(out["additionalContext"])
        assert context == {"error": "disk full", "warning": _WARNING}

    @pytest.mark.parametrize(
        ("tool", "payload"),
        [
            ("model", {"model": "eleven_v3", "voice": "matilda"}),
            ("provider", {"provider": "polly", "voice": "joanna"}),
            ("voice", {"voice": "matilda"}),
            ("enablement", {"action": "enable", "enabled": True}),
        ],
    )
    def test_switch_tools_show_the_warning(
        self, tool: str, payload: dict[str, object]
    ) -> None:
        # No dedicated formatter: the whole reply is the panel, and the panel
        # text is also what the agent reads, so the warning reaches both.
        reply = payload | {"warning": _WARNING}
        out = _run_hook(tool, reply)
        assert json.loads(out["updatedMCPToolOutput"]) == reply


def _selection_reply(result: str, message: str = "") -> dict[str, object]:
    return {
        "provider": "polly",
        "model": "neural",
        "voice": "Joanna",
        "result": result,
        "message": message,
    }


class TestSelectionReplyIsNotAnEnvelope:
    """A select_voice reply carries ``result`` beside other keys.

    Only an object whose sole key is ``result`` is an MCP envelope; unwrapping
    the selection reply turned its result code into the whole payload.
    """

    @pytest.mark.parametrize("tool", ["provider", "model", "voice"])
    @pytest.mark.parametrize("code", ["ok", "reselected"])
    def test_success_panel_names_provider_model_voice(
        self, tool: str, code: str
    ) -> None:
        reply = _selection_reply(code)
        out = _invoke(
            tool,
            json.dumps(reply),
            tool_input={"name": "polly"},
        )
        suffix = "" if code == "ok" else f" ({code})"
        assert out["updatedMCPToolOutput"] == f"♪ polly · neural · Joanna{suffix}"
        assert json.loads(out["additionalContext"]) == reply

    def test_refusal_panel_shows_the_code(self) -> None:
        reply = _selection_reply("noCredentials", "no polly credentials")
        out = _invoke("provider", json.dumps(reply), tool_input={"name": "polly"})
        panel = out["updatedMCPToolOutput"]
        assert panel.startswith("♪ polly · neural · Joanna (noCredentials)")
        assert "♪ error" not in panel
        assert json.loads(out["additionalContext"]) == reply

    def test_true_envelope_still_unwraps(self) -> None:
        inner = _VOICE_OFF
        out = _run_hook("speak", {"result": json.dumps(inner)})
        assert out["updatedMCPToolOutput"] == _VOICE_OFF["message"]
        assert json.loads(out["additionalContext"]) == inner

    def test_refusal_with_no_selection_has_no_empty_segment(self) -> None:
        reply: dict[str, object] = {"result": "emptyRoster", "message": ""}
        out = _invoke("provider", json.dumps(reply), tool_input={"name": "polly"})
        assert out["updatedMCPToolOutput"] == "♪ (emptyRoster)"
        assert json.loads(out["additionalContext"]) == reply
