"""Static assertions over the shell hook scripts in plugin/hooks/.

The shell scripts cannot be unit-tested in-process, so these checks
guard the two structural invariants the cwd fix relies on: the gate
references the current config filenames, and the dead daemon relay and
config.md is never named.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

_HOOKS_DIR = Path(__file__).resolve().parent.parent / "plugin" / "hooks"
_SCRIPTS = (
    "notify.sh",
    "notify-permission.sh",
    "vibe-nudge.sh",
    "subagent.sh",
    "farewell.sh",
    "pre-compact.sh",
    "acknowledge.sh",
)


def _read(name: str) -> str:
    return (_HOOKS_DIR / name).read_text(encoding="utf-8")


class TestHookScripts:
    @pytest.mark.parametrize("name", _SCRIPTS)
    def test_no_dead_relay_or_legacy_config(self, name: str) -> None:
        text = _read(name)
        assert "mcp-proxy" not in text
        assert "serve.port" not in text
        assert "serve.token" not in text
        assert "config.md" not in text

    @pytest.mark.parametrize("name", _SCRIPTS)
    def test_gate_uses_enabled_marker(self, name: str) -> None:
        # Per-repo opt-in: an audio hook is silent unless the effective
        # enablement gate (TED-24) passes and the vox CLI is installed.
        text = _read(name)
        assert "vox_hook_is_enabled" in text
        assert "command -v vox" in text

    @pytest.mark.parametrize("name", _SCRIPTS)
    def test_gate_drops_retired_config_presence_check(self, name: str) -> None:
        # The marker supersedes the old vox.md/vox.local.md presence gate;
        # keeping it would fire audio in a disabled repo whose config is dormant.
        text = _read(name)
        assert ".punt-labs/vox/vox.md" not in text
        assert ".punt-labs/vox/vox.local.md" not in text

    @pytest.mark.parametrize("name", _SCRIPTS)
    def test_extracts_cwd_from_stdin(self, name: str) -> None:
        text = _read(name)
        assert "vox_hook_payload_field cwd" in text


class TestVibeNudgeHook:
    """The auto-vibe nudge must inject context, never block or run async."""

    def test_script_never_emits_a_decision(self) -> None:
        # Non-blocking by construction: blocking is the Stop hook's job.
        assert "decision" not in _read("vibe-nudge.sh")

    def test_registered_synchronously(self) -> None:
        # Only synchronous UserPromptSubmit stdout is injected as
        # additionalContext; an async registration would silently drop it.
        config = json.loads((_HOOKS_DIR / "hooks.json").read_text(encoding="utf-8"))
        entries = [
            hook
            for group in config["hooks"]["UserPromptSubmit"]
            for hook in group["hooks"]
            if hook["command"].endswith("vibe-nudge.sh")
        ]
        assert len(entries) == 1
        assert "async" not in entries[0]


class TestNameCallerHook:
    """The hook that says which session a mic call comes from."""

    @staticmethod
    def _entry() -> dict[str, object]:
        config = json.loads((_HOOKS_DIR / "hooks.json").read_text(encoding="utf-8"))
        [group] = [
            group
            for group in config["hooks"]["PreToolUse"]
            if group["hooks"][0]["command"].endswith("name-caller.sh")
        ]
        return {"matcher": group["matcher"], **group["hooks"][0]}

    def test_registered_synchronously(self) -> None:
        # An async hook's updatedInput is dropped.
        assert "async" not in self._entry()

    @pytest.mark.parametrize(
        ("tool", "stamped"),
        [
            ("mcp__plugin_vox_mic__vibe", True),
            ("mcp__plugin_vox-dev_mic__unmute", True),
            ("mcp__mic__status", True),
            ("mcp__plugin_lux_lux__status", False),
            ("mcp__plugin_other_mic__vibe", False),
            ("Bash", False),
        ],
    )
    def test_it_matches_its_own_server_and_no_other(
        self, tool: str, stamped: bool
    ) -> None:
        matcher = str(self._entry()["matcher"])
        assert (re.fullmatch(matcher, tool) is not None) is stamped

    @staticmethod
    def _run(tmp_path: Path, path: str, payload: str) -> dict[str, object]:
        env = {"PATH": path, "HOME": str(tmp_path), "CLAUDE_PID": str(os.getpid())}
        done = subprocess.run(
            ["/bin/bash", str(_HOOKS_DIR / "name-caller.sh")],
            input=payload,
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
            check=True,
        )
        output: dict[str, object] = json.loads(done.stdout)["hookSpecificOutput"]
        return output

    @pytest.mark.subprocess
    def test_the_script_stamps_the_session_and_this_ancestor(
        self, tmp_path: Path
    ) -> None:
        path = f"{Path(sys.executable).parent}{os.pathsep}/usr/bin{os.pathsep}/bin"
        call = {"session_id": "s1", "cwd": "/work/a", "tool_input": {"mood": "calm"}}
        payload = json.dumps(call)
        output = self._run(tmp_path, path, payload)
        assert output["updatedInput"] == {
            "mood": "calm",
            "_caller": {
                "session_id": "s1",
                "agent_id": str(os.getpid()),
                "cwd": "/work/a",
            },
        }

    @pytest.mark.subprocess
    @pytest.mark.parametrize("payload", ["", "{not json", "[]"])
    def test_the_script_denies_what_it_cannot_read(
        self, tmp_path: Path, payload: str
    ) -> None:
        path = f"{Path(sys.executable).parent}{os.pathsep}/usr/bin{os.pathsep}/bin"
        assert self._run(tmp_path, path, payload)["permissionDecision"] == "deny"

    @pytest.mark.subprocess
    @pytest.mark.parametrize(
        "vox", ["exit 2", "exit 0", None], ids=["older", "mute", "absent"]
    )
    def test_a_vox_that_cannot_answer_denies_the_call_and_says_why(
        self, tmp_path: Path, vox: str | None
    ) -> None:
        if vox is not None:
            stub = tmp_path / "vox"
            stub.write_text(f"#!/bin/sh\n{vox}\n")
            stub.chmod(0o755)
        output = self._run(tmp_path, str(tmp_path), "{}")
        assert output["permissionDecision"] == "deny"
        assert "vox doctor" in str(output["permissionDecisionReason"])
