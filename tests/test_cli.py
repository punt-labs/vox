"""Tests for punt_vox.__main__ (typer CLI)."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, call, patch

import click
import pytest
import typer
from _cli_introspect import command_opts, option_help
from _config_resolvers import resolver_at
from _git_sandbox import break_head, init_repo
from _lifecycle_fakes import FakeWorld, lifecycle
from typer.testing import CliRunner

from punt_vox.__main__ import app
from punt_vox.cli.commands.worker_requests import WorkerRequests
from punt_vox.cli.daemon import DaemonCli
from punt_vox.client.daemon_control import DaemonControl
from punt_vox.client.results import RecordResult, SynthesizeResult
from punt_vox.core.client_errors import (
    VoxdConnectionError,
    VoxdProtocolError,
    VoxdRefusedError,
    VoxdRejectionError,
)
from punt_vox.core.config import ConfigStore
from punt_vox.core.config_lock import ConfigLock
from punt_vox.core.dirs import (
    find_config_dir as real_find_config_dir,
    writable_config_dir as real_writable_config_dir,
)
from punt_vox.core.types.health import HealthStatus
from punt_vox.core.types.synthesis import SynthesisSpec
from punt_vox.core.types.voice_tuning import VoiceTuning
from punt_vox.core.voice_target import VoiceTarget
from punt_vox.setup.service.lifecycle_report import (
    LifecycleOutcome,
    LifecycleRefusedError,
    LifecycleReport,
    LifecycleVerb,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from typer.testing import Result


_CLI = "punt_vox.cli.speech_cli"
_SETTINGS = "punt_vox.cli.settings_cli"
_SYSTEM = "punt_vox.cli.system_cli"
_CLI_DAEMON = "punt_vox.cli.daemon"
_CLI_DESKTOP = "punt_vox.cli.desktop"


@pytest.mark.parametrize("command", [("say",), ("rec", "new")])
@pytest.mark.parametrize("rich", ["0", "1"])
def test_batch_json_lines_help_preserves_shell_example(
    command: tuple[str, ...], rich: str
) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "punt_vox", *command, "--help"],
        env={
            **os.environ,
            "TYPER_USE_RICH": rich,
            "TERMINAL_WIDTH": "55",
            "COLUMNS": "55",
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "\b" not in result.stdout
    stdout = click.unstyle(result.stdout)
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    assert "status=0" in lines, result.stdout
    start = lines.index("status=0")
    assert lines[start : start + 5] == [
        "status=0",
        f"vox {' '.join(command)} --from in.json --json >out.jsonl ||",
        "status=$?",
        "jq -c . out.jsonl",
        'echo "Vox exit status: $status" >&2',
    ]


@pytest.mark.parametrize(
    "args",
    [
        ["--help"],
        ["hook", "user-prompt-submit"],
        ["call", "--help"],
        ["call", "stop", "--help"],
    ],
)
def test_cli_does_not_import_live_call_stack(args: list[str], tmp_path: Path) -> None:
    config_dir = tmp_path / ".punt-labs" / "vox"
    config_dir.mkdir(parents=True)
    (config_dir / "vox.md").write_text('---\nnotify: "y"\n---\n', encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from punt_vox.__main__ import app

try:
    app()
finally:
    for name in (
        "punt_vox.daemon.voice_call.call",
        "punt_vox.daemon.voice_call.inputs",
        "elevenlabs",
    ):
        if name in sys.modules:
            raise SystemExit(f"unexpected startup import: {name}")
""",
            *args,
        ],
        input=json.dumps({"cwd": str(tmp_path)}),
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


# ---------------------------------------------------------------------------
# say tests
# ---------------------------------------------------------------------------


class TestSayCommand:
    @pytest.mark.parametrize("command", [["say"], ["rec", "new"]])
    @pytest.mark.parametrize("quiet_position", [None, "global", "command"])
    @patch("punt_vox.cli.rec.VoxClientSync")
    @patch(f"{_CLI}.VoxClientSync")
    def test_ignored_rate_warning_goes_to_stderr_with_json_output(
        self,
        say_client: MagicMock,
        rec_client: MagicMock,
        command: list[str],
        quiet_position: str | None,
    ) -> None:
        warning = "ElevenLabs ignores the requested speech rate (120%)."

        def synthesize(*_args: object, **_kwargs: object) -> SynthesizeResult:
            return SynthesizeResult(request_id="r1", warning=warning)

        def record(*_args: object, **_kwargs: object) -> RecordResult:
            return RecordResult("r1", "r1", Path("recordings/r1"), 100, warning=warning)

        say_client.return_value.synthesize.side_effect = synthesize
        rec_client.return_value.record.side_effect = record

        args = [
            *command,
            "hello",
            "--provider",
            "elevenlabs",
            "--rate",
            "120",
            "--json",
        ]
        if quiet_position == "global":
            args.insert(0, "--quiet")
        elif quiet_position == "command":
            args.append("--quiet")
        result = CliRunner().invoke(app, args)

        assert result.exit_code == 0, result.output
        stdout = json.loads(result.stdout)
        assert stdout["id"] == "r1"
        assert "warning" not in stdout
        if quiet_position is None:
            assert result.stderr == f"Warning: {warning}\n"
        else:
            assert result.stderr == ""

    @pytest.mark.parametrize("command", [["say"], ["rec", "new"]])
    @pytest.mark.parametrize("rate", ["0", "-1"])
    @patch("punt_vox.cli.rec.VoxClientSync")
    @patch(f"{_CLI}.VoxClientSync")
    def test_nonpositive_rate_rejected_before_client(
        self,
        say_client: MagicMock,
        rec_client: MagicMock,
        command: list[str],
        rate: str,
    ) -> None:
        def synthesize(*_args: object, **_kwargs: object) -> SynthesizeResult:
            return SynthesizeResult(request_id="abc123")

        def record(*_args: object, **_kwargs: object) -> RecordResult:
            return RecordResult(
                "abc123", "abc123.mp3", Path("recordings/abc123.mp3"), 100
            )

        say_client.return_value.synthesize.side_effect = synthesize
        rec_client.return_value.record.side_effect = record
        result = CliRunner().invoke(
            app,
            [*command, "hello", "--provider", "elevenlabs", "--rate", rate, "--json"],
        )

        assert result.exit_code == 2, result.output
        assert json.loads(result.stdout) == {
            "error": f"Invalid value: rate must be greater than 0, got {rate}"
        }
        say_client.assert_not_called()
        rec_client.assert_not_called()

    @pytest.mark.parametrize("command", [["say"], ["rec", "new"]])
    @pytest.mark.parametrize("flags", [[], ["--json"]])
    @pytest.mark.parametrize("text", ["positional speech", "-", ""])
    @patch("punt_vox.cli.rec.VoxClientSync")
    @patch(f"{_CLI}.VoxClientSync")
    def test_text_and_from_are_mutually_exclusive(
        self,
        say_client: MagicMock,
        rec_client: MagicMock,
        tmp_path: Path,
        command: list[str],
        flags: list[str],
        text: str,
    ) -> None:
        source = tmp_path / "segments.json"
        source.write_text('["file speech"]', encoding="utf-8")
        say_client.return_value.synthesize.return_value = SynthesizeResult("abc123")
        rec_client.return_value.record.return_value = RecordResult(
            "abc123", "abc123.mp3", Path("recordings/abc123.mp3"), 100
        )

        result = CliRunner().invoke(
            app, [*flags, *command, text, "--from", str(source), "--provider", "espeak"]
        )

        message = "Invalid value: TEXT and --from are mutually exclusive."
        assert result.exit_code == 2, result.output
        if flags:
            assert json.loads(result.stdout) == {"error": message}
            assert result.stderr == ""
        else:
            assert result.stdout == ""
            assert message in click.unstyle(result.stderr)
        say_client.assert_not_called()
        rec_client.assert_not_called()

    @patch("punt_vox.cli.rec.VoxClientSync")
    @patch(f"{_CLI}.VoxClientSync")
    def test_say_and_rec_new_forward_the_same_segments_and_settings(
        self,
        say_client: MagicMock,
        rec_client: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        segment_results: tuple[
            Callable[[str, SynthesisSpec, int | None], SynthesizeResult],
            Callable[[str, SynthesisSpec, str | None], RecordResult],
        ] = (
            lambda _text, _spec, once: SynthesizeResult(request_id="abc123"),
            lambda _text, _spec, name: RecordResult(
                "abc123", "abc123.mp3", Path("recordings/abc123.mp3"), 100
            ),
        )
        say_call = say_client.return_value.synthesize
        rec_call = rec_client.return_value.record
        say_call.side_effect, rec_call.side_effect = segment_results
        source = tmp_path / "segments.json"
        source.write_text('["first", {"text": "second"}]', encoding="utf-8")
        options = [
            "--from",
            str(source),
            "--provider",
            "elevenlabs",
            "--model",
            "eleven_v3",
            "--voice",
            "@adam",
            "--lang",
            "de",
            "--rate",
            "105",
            "--stability",
            "0.4",
            "--similarity",
            "0.6",
            "--style",
            "0.2",
            "--speaker-boost",
        ]

        for command in (["say"], ["rec", "new"]):
            result = CliRunner().invoke(app, [*command, *options])
            assert result.exit_code == 0, result.output

        spec = SynthesisSpec(
            provider="elevenlabs",
            model="eleven_v3",
            voice="adam",
            language="de",
            rate=105,
            tuning=VoiceTuning(
                stability=0.4,
                similarity=0.6,
                style=0.2,
                speaker_boost=True,
            ),
        )
        expected = [("first", spec), ("second", spec)]
        assert [call.args for call in say_call.call_args_list] == expected
        assert [call.args for call in rec_call.call_args_list] == expected

    @pytest.mark.usefixtures("conflicting_provider_environment")
    @pytest.mark.parametrize(
        ("provider_args", "expected"),
        [
            ([], ("elevenlabs", "eleven_v3", "adam")),
            (["--provider", "polly"], ("polly", None, None)),
            (
                ["--provider", "openai", "--model", "tts-1-hd"],
                ("openai", "tts-1-hd", None),
            ),
        ],
        ids=["repo-default", "explicit-provider", "explicit-model"],
    )
    @patch(f"{_CLI}.VoxClientSync")
    def test_say_provider_ignores_environment(
        self,
        mock_client_cls: MagicMock,
        provider_args: list[str],
        expected: tuple[str, str | None, str | None],
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        synthesize = mock_client_cls.return_value.synthesize
        synthesize.return_value = SynthesizeResult(request_id="abc123")

        result = CliRunner().invoke(app, ["say", "hello", *provider_args])

        assert result.exit_code == 0, result.output
        synthesize.assert_called_once()
        spec = synthesize.call_args.args[1]
        assert (spec.provider, spec.model, spec.voice) == expected

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_basic(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc123")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 0
        mock_instance.synthesize.assert_called_once()
        call_kwargs = mock_instance.synthesize.call_args
        assert call_kwargs[0][0] == "hello"

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_reports_that_a_dropped_text_was_not_spoken(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_client_cls.return_value.synthesize.return_value = SynthesizeResult(
            request_id="abc123", dropped="voice_call"
        )

        result = CliRunner().invoke(app, ["say", "hello"])

        assert result.exit_code == 0, result.output
        assert "not spoken: a voice call took the output" in result.output
        assert "hello" not in result.output

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_custom_voice(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc123")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "Hallo", "--voice", "hans"])

        assert result.exit_code == 0
        call_kwargs = mock_instance.synthesize.call_args
        assert call_kwargs.args[1].voice == "hans"

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_fills_provider_through_session_spec_for_repo(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        """Regression: ``_fill_from_state`` must route through
        ``SessionSpec.for_repo()`` -- the one config-lookup path every
        synthesis surface is meant to share -- not a private, duplicated
        ``ConfigStore(find_config_dir() or DEFAULT_CONFIG_DIR).read()``
        that would silently drift from ``vox rec new``/``vox call``'s.
        """
        from punt_vox.client.results import SynthesizeResult
        from punt_vox.core.session_spec import SessionSpec

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc123")

        runner = CliRunner()
        with patch.object(
            SessionSpec, "for_repo", wraps=SessionSpec.for_repo
        ) as spy_for_repo:
            result = runner.invoke(app, ["say", "hello"])
        assert result.exit_code == 0
        spy_for_repo.assert_called_once()

    def test_say_no_provider_shows_cli_guidance_not_mcp(
        self, hermetic_config: Path
    ) -> None:
        """SessionSpec._resolve_provider raises the MCP-flavored for_mcp()
        message by default -- the CLI must show `vox provider`, the runnable
        fix for a terminal user, never `mic:provider` (an MCP-only tool)."""
        (hermetic_config / "vox.md").write_text("---\n---\n")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 1
        assert "vox provider" in result.output
        assert "mic:provider" not in result.output

    def test_say_no_text_fails(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["say"])
        assert result.exit_code != 0

    def test_say_help_no_percent_escape_leak(self) -> None:
        # Regression: `--rate` help text once carried a Click printf-style `%%`
        # escape that leaked as a literal double-percent in rendered help.
        runner = CliRunner()
        result = runner.invoke(app, ["say", "--help"])
        assert result.exit_code == 0
        assert "%%" not in result.output

    @pytest.mark.parametrize("option", ["--language", "--rate"])
    def test_say_and_rec_new_share_synthesis_help(self, option: str) -> None:
        assert option_help("say", option=option) == option_help(
            "rec", "new", option=option
        )

    def test_say_once_help_documents_zero(self) -> None:
        assert "Use 0 or omit the option to play every time." in option_help(
            "say", option="--once"
        )

    @pytest.mark.parametrize(
        ("once_args", "expected_ttl"),
        [
            ([], None),
            (["--once", "0"], None),
            (["--once", "60"], 60),
        ],
    )
    @patch(f"{_CLI}.VoxClientSync")
    def test_say_once_passes_ttl_to_client(
        self,
        mock_client_cls: MagicMock,
        once_args: list[str],
        expected_ttl: int | None,
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        synthesize = mock_client_cls.return_value.synthesize
        synthesize.return_value = SynthesizeResult(request_id="abc123")

        result = CliRunner().invoke(
            app, ["say", "hello", "--provider", "espeak", *once_args]
        )

        assert result.exit_code == 0, result.output
        synthesize.assert_called_once()
        assert synthesize.call_args.kwargs["once"] == expected_ttl

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_once_json_reports_deduplicated_playback(
        self, mock_client_cls: MagicMock
    ) -> None:
        mock_client_cls.return_value.synthesize.return_value = SynthesizeResult(
            request_id="abc123",
            deduped=True,
            original_played_at=1700000000.0,
            ttl_seconds_remaining=42.0,
        )

        result = CliRunner().invoke(
            app, ["say", "hello", "--provider", "espeak", "--once", "60", "--json"]
        )

        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {
            "id": "abc123",
            "deduped": True,
            "original_played_at": 1700000000.0,
            "ttl_seconds_remaining": 42.0,
        }

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_connection_error(
        self,
        mock_client_cls: MagicMock,
    ) -> None:
        from punt_vox.core.client_errors import VoxdConnectionError

        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.side_effect = VoxdConnectionError("not running")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 1
        assert "not running" in result.output

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_api_key_forwards_to_client(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        """--api-key value is forwarded to client.synthesize(api_key=...).

        Per-call key isolation — the user provides a billing-attribution
        key on this single call.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(
            app, ["say", "billable work", "--api-key", "sk_project_a"]
        )

        assert result.exit_code == 0
        mock_instance.synthesize.assert_called_once()
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_project_a"

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_api_key_not_echoed_to_output(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        """The api key must never appear in stdout, stderr, or logs.

        Security invariant: a secret passed on the command line should
        survive only long enough to reach voxd over the local WebSocket.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        secret = "sk_SECRET_never_echo"
        result = runner.invoke(app, ["say", "hello world", "--api-key", secret])

        assert result.exit_code == 0
        assert secret not in result.output
        # JSON mode also must not echo it — the payload only includes id.
        result_json = runner.invoke(
            app,
            ["--json", "say", "hello world", "--api-key", secret],
        )
        assert result_json.exit_code == 0
        assert secret not in result_json.output

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_api_key_empty_argv_normalized_to_none(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An empty ``--api-key ""`` normalizes to None (anonymous path).

        Symmetric with ``VOX_API_KEY=""``: both mean "no key on this
        path, fall through to file/stdin or anonymous". Replaces the
        previous behavior that raised BadParameter, which shadowed
        mutual-exclusion errors when the env var happened to be set to
        the empty string in CI.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key", ""])
        assert result.exit_code == 0, result.output
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key is None

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_no_api_key_omits_kwarg(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        """Without --api-key, the client is called with api_key=None.

        A None value lets voxd fall back to the keys.env default.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 0
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key is None

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_preserves_vibe_tags(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        """Vibe tags must reach voxd with brackets intact.

        The daemon owns normalization. Stripping brackets in the CLI would leave
        alert and serious as plain words, preventing the daemon from recognizing
        vibe tags.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc123")

        runner = CliRunner()
        text = "Wall from claude: test 1, 2, 1, 2 [alert] [serious]"
        result = runner.invoke(app, ["say", text])

        assert result.exit_code == 0
        sent_text = mock_instance.synthesize.call_args[0][0]
        assert "[alert]" in sent_text
        assert "[serious]" in sent_text
        assert "alert serious" not in sent_text


# ---------------------------------------------------------------------------
# API key input path tests
#
# The concern: ``--api-key <value>`` on the command line exposes the
# secret via ``ps``, ``/proc/*/cmdline``, shell history, and terminal
# recordings. Fix keeps ``--api-key`` for back-compat but adds three
# safer input paths (file, stdin, VOX_API_KEY env var) and emits a
# stderr warning when the caller used the argv path directly.
# ---------------------------------------------------------------------------


class TestApiKeyInputPaths:
    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_from_env_var_no_warning(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """VOX_API_KEY populates api_key without firing the argv warning.

        ``/proc/<pid>/environ`` is owner-only by default, so env vars
        are materially harder to snoop than argv. This path must not
        warn.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("VOX_API_KEY", "sk_env_var_test")
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 0
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_env_var_test"
        assert "warning: --api-key on the command line" not in result.stderr

    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_from_argv_emits_warning(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Literal --api-key on the command line emits the stderr warning.

        The key still flows through to the client (back-compat), but
        the user is told loudly that argv is exposed via ps and
        history.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key", "sk_argv_direct"])

        assert result.exit_code == 0
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_argv_direct"
        assert "warning: --api-key on the command line" in result.stderr
        assert "VOX_API_KEY" in result.stderr
        assert "--api-key-file" in result.stderr
        assert "--api-key-stdin" in result.stderr

    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_file_valid(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """--api-key-file <path> (mode 0600) delivers the key with no warning.

        Trailing newline is stripped. This is the recommended path
        for stored keys.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        key_path = tmp_path / "key.txt"
        key_path.write_text("sk_file_test\n", encoding="utf-8")
        key_path.chmod(0o600)

        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key-file", str(key_path)])

        assert result.exit_code == 0
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_file_test"
        assert "warning: --api-key on the command line" not in result.stderr
        assert "accessible to group or other" not in result.stderr

    @pytest.mark.parametrize(
        ("mode", "should_warn", "label"),
        [
            (0o644, True, "world-readable"),
            (0o640, True, "group-readable only"),
            (0o660, True, "group-writable only"),
            (0o600, False, "owner-only (safe)"),
        ],
    )
    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_file_loose_permissions_warn(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        mode: int,
        should_warn: bool,
        label: str,
    ) -> None:
        """Any group or other permission bit fires the advisory warning.

        ``mode & 0o077`` catches 0644 (world-readable), 0640
        (group-readable only), 0660 (group-writable only), and so on.
        Only 0600 is silent. A narrower ``mode & 0o004`` check would
        miss the group-readable case, exposing credentials on shared
        Unix systems where the file's group contains ``nobody``,
        ``www-data``, or a shared-dev account.

        The warning is advisory, not blocking: the call still succeeds
        and the key reaches the client. Matches the keys.env
        permission handling style.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        key_path = tmp_path / "key.txt"
        key_path.write_text("sk_mode_test\n", encoding="utf-8")
        key_path.chmod(mode)

        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key-file", str(key_path)])

        assert result.exit_code == 0, f"{label}: cli exited {result.exit_code}"
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_mode_test"
        if should_warn:
            assert "accessible to group or other" in result.stderr, (
                f"{label} (mode {oct(mode)}): expected permission warning, "
                f"got stderr={result.stderr!r}"
            )
            assert "chmod 600" in result.stderr, (
                f"{label} (mode {oct(mode)}): expected remediation hint, "
                f"got stderr={result.stderr!r}"
            )
        else:
            assert "accessible to group or other" not in result.stderr, (
                f"{label} (mode {oct(mode)}): did not expect permission "
                f"warning, got stderr={result.stderr!r}"
            )

    def test_api_key_file_not_found(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A missing path is a BadParameter, not a crash.

        Asserts against ``result.exception`` (the raw BadParameter) rather
        than the rendered ``result.output``/``result.stderr`` because Click's
        rich error box wraps the message at terminal width. On a narrow
        terminal (``COLUMNS`` ~80, the no-tty default) "is not a file" splits
        across lines, breaking the substring match. ``standalone_mode=False``
        makes Click re-raise BadParameter instead of rendering it, so the
        message is unwrapped -- the same fix its sibling mutual-exclusion tests
        already carry.
        """
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        missing = tmp_path / "does_not_exist"

        runner = CliRunner()
        result = runner.invoke(
            app,
            ["say", "hello", "--api-key-file", str(missing)],
            standalone_mode=False,
        )

        assert result.exit_code != 0
        assert isinstance(result.exception, typer.BadParameter), (
            f"expected BadParameter, got "
            f"{type(result.exception).__name__}: {result.exception}"
        )
        assert "is not a file" in str(result.exception)

    def test_api_key_file_empty(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An empty file is a BadParameter: never silently fall through."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        key_path = tmp_path / "empty.txt"
        key_path.write_text("", encoding="utf-8")
        key_path.chmod(0o600)

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key-file", str(key_path)])

        assert result.exit_code != 0
        # The error box wraps at a width that depends on the length of the
        # temp path, so "is" and "empty" can land on different lines.
        shown = (result.output + result.stderr).replace("│", " ")
        assert "is empty" in " ".join(shown.split())

    def test_api_key_file_not_utf8_json(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A non-UTF-8 key file is a usage error with a JSON envelope, no traceback."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        key_path = tmp_path / "key.bin"
        key_path.write_bytes(b"\xffsk_secret\n")
        key_path.chmod(0o600)

        runner = CliRunner()
        result = runner.invoke(
            app, ["--json", "say", "hello", "--api-key-file", str(key_path)]
        )

        assert result.exit_code == 2
        assert not isinstance(result.exception, UnicodeDecodeError)
        payload = json.loads(result.output)
        assert payload == {
            "error": f"Invalid value: --api-key-file: {key_path} is not valid UTF-8"
        }

    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_stdin_pipe(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """--api-key-stdin reads one line of piped stdin, strips, no warning.

        Intended usage: ``pass show vox/proj | vox say ... --api-key-stdin``.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(
            app,
            ["say", "hello", "--api-key-stdin"],
            input="sk_stdin_test\n",
        )

        assert result.exit_code == 0, result.output
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_stdin_test"
        assert "warning: --api-key on the command line" not in result.stderr

    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_stdin_leaves_remaining_text_for_speech(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        synthesize = mock_client_cls.return_value.synthesize
        synthesize.return_value = SynthesizeResult(request_id="abc")

        result = CliRunner(charset="UTF-8").invoke(
            app,
            ["say", "--api-key-stdin", "-"],
            input="sk_stdin_test\nhello world\nsecond line\n",
        )

        assert result.exit_code == 0, result.output
        text, spec = synthesize.call_args.args
        assert text == "hello world\nsecond line"
        assert spec.api_key == "sk_stdin_test"

    def test_api_key_stdin_rejects_tty(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """--api-key-stdin refuses to read when stdin is a tty.

        Interactive prompts would surprise scripts that forgot to
        pipe. The user almost certainly wanted piped input.

        This exercises the helper directly rather than going through
        CliRunner.invoke because click's runner swaps ``sys.stdin``
        for a BytesIO during invocation, so a monkeypatched ``isatty``
        on the real stdin would be masked. The helper is module-level
        and the tty branch is the contract we care about.
        """
        import typer

        from punt_vox.cli.api_key_resolver import (
            ApiKeyResolver,
        )

        fake_stdin = MagicMock()
        fake_stdin.isatty.return_value = True
        monkeypatch.setattr("punt_vox.cli.api_key_resolver.sys.stdin", fake_stdin)

        try:
            ApiKeyResolver._read_stdin()
        except typer.BadParameter as exc:
            assert "requires piped input" in str(exc)
        else:  # pragma: no cover — forces the failure path
            raise AssertionError("expected typer.BadParameter for tty stdin")

    def test_api_key_stdin_empty_input(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Empty stdin is a BadParameter, not a silent fall-through."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key-stdin"], input="")

        assert result.exit_code != 0
        assert "empty input" in result.output or "empty input" in result.stderr

    def test_api_key_mutual_exclusion_file_and_stdin(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """--api-key-file and --api-key-stdin together is a BadParameter.

        Asserts against ``result.exception`` (the raw BadParameter) rather
        than ``result.output``/``result.stderr`` because Click's rich error
        box wraps the rendered message at terminal width. On CI runners
        with narrow ``COLUMNS`` (~80 or less) the flag names and even
        "mutually exclusive" split across lines, breaking substring
        matches. ``standalone_mode=False`` makes Click re-raise
        BadParameter instead of rendering it and calling ``sys.exit`` —
        so ``result.exception`` holds the unwrapped message, which keeps
        the check deterministic in CI.
        """
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        key_path = tmp_path / "key.txt"
        key_path.write_text("sk_file\n", encoding="utf-8")
        key_path.chmod(0o600)

        runner = CliRunner()
        result = runner.invoke(
            app,
            [
                "say",
                "hello",
                "--api-key-file",
                str(key_path),
                "--api-key-stdin",
            ],
            input="sk_stdin\n",
            standalone_mode=False,
        )

        assert result.exit_code != 0
        assert isinstance(result.exception, typer.BadParameter), (
            f"expected BadParameter, got "
            f"{type(result.exception).__name__}: {result.exception}"
        )
        exception_msg = str(result.exception)
        assert "mutually exclusive" in exception_msg
        assert "--api-key-file" in exception_msg
        assert "--api-key-stdin" in exception_msg

    def test_api_key_mutual_exclusion_argv_and_file(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """--api-key and --api-key-file together is a BadParameter.

        Asserts against ``result.exception`` for the same reason as
        ``test_api_key_mutual_exclusion_file_and_stdin`` — Click wraps
        the rendered error at terminal width, so substring matches on
        the rendered output are terminal-width sensitive.
        """
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        key_path = tmp_path / "key.txt"
        key_path.write_text("sk_file\n", encoding="utf-8")
        key_path.chmod(0o600)

        runner = CliRunner()
        result = runner.invoke(
            app,
            [
                "say",
                "hello",
                "--api-key",
                "sk_argv",
                "--api-key-file",
                str(key_path),
            ],
            standalone_mode=False,
        )

        assert result.exit_code != 0
        assert isinstance(result.exception, typer.BadParameter), (
            f"expected BadParameter, got "
            f"{type(result.exception).__name__}: {result.exception}"
        )
        exception_msg = str(result.exception)
        assert "mutually exclusive" in exception_msg
        assert "--api-key" in exception_msg
        assert "--api-key-file" in exception_msg

    @patch(f"{_CLI}.VoxClientSync")
    def test_api_key_none_source_passes_none(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With no api_key source, the client receives api_key=None.

        voxd then falls back to the ambient keys.env value. Regression
        guard that resolve returns None, not an empty string, when
        nothing is configured.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 0
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key is None
        assert "warning: --api-key on the command line" not in result.stderr

    # ------------------------------------------------------------------
    # Empty VOX_API_KEY must not shadow mutual exclusion.
    #
    # Real-world trigger: a CI pipeline exports VOX_API_KEY="" globally
    # (because some jobs use vox and others don't) and then tries to
    # pass --api-key-file or --api-key-stdin on a specific call. Before
    # the fix the empty env var short-circuited to a "cannot be empty"
    # BadParameter before the mutual exclusion check ran. After the
    # fix the empty env string is normalized to None and the file or
    # stdin path proceeds.
    # ------------------------------------------------------------------

    @patch(f"{_CLI}.VoxClientSync")
    def test_empty_vox_api_key_env_does_not_block_file_path(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``VOX_API_KEY=""`` + ``--api-key-file <path>`` uses the file.

        The empty env var must not masquerade as a fourth source, nor
        raise a "cannot be empty" error that hides the intended file
        path from the user.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("VOX_API_KEY", "")
        key_path = tmp_path / "key.txt"
        key_path.write_text("sk_file_from_empty_env\n", encoding="utf-8")
        key_path.chmod(0o600)

        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key-file", str(key_path)])

        assert result.exit_code == 0, result.output
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_file_from_empty_env"
        assert "cannot be empty" not in result.output
        assert "mutually exclusive" not in result.output

    @patch(f"{_CLI}.VoxClientSync")
    def test_empty_vox_api_key_env_does_not_block_stdin_path(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``VOX_API_KEY=""`` + ``--api-key-stdin`` uses the piped value."""
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("VOX_API_KEY", "")
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(
            app,
            ["say", "hello", "--api-key-stdin"],
            input="sk_stdin_from_empty_env\n",
        )

        assert result.exit_code == 0, result.output
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key == "sk_stdin_from_empty_env"
        assert "cannot be empty" not in result.output
        assert "mutually exclusive" not in result.output

    @patch(f"{_CLI}.VoxClientSync")
    def test_empty_vox_api_key_env_alone_anonymous(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``VOX_API_KEY=""`` with no other source: anonymous, not an error.

        voxd falls back to the ambient keys.env default.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("VOX_API_KEY", "")
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello"])

        assert result.exit_code == 0, result.output
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key is None

    @patch(f"{_CLI}.VoxClientSync")
    def test_explicit_empty_argv_api_key_also_normalized(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Literal ``--api-key ""`` on argv normalizes to None.

        Locks in symmetric behavior with the env-var path: both the
        empty env value and an explicit empty argv value mean "no
        key", not "user error". Pairs with
        ``test_say_api_key_empty_argv_normalized_to_none`` above in
        TestSayCommand, but lives here as well so the full
        empty-source story sits in one place.
        """
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("VOX_API_KEY", raising=False)
        mock_instance = mock_client_cls.return_value
        mock_instance.synthesize.return_value = SynthesizeResult(request_id="abc")

        runner = CliRunner()
        result = runner.invoke(app, ["say", "hello", "--api-key", ""])

        assert result.exit_code == 0, result.output
        spec = mock_instance.synthesize.call_args.args[1]
        assert spec.api_key is None


# ---------------------------------------------------------------------------
# vibe tests
# ---------------------------------------------------------------------------


class TestVibeCommand:
    @pytest.mark.parametrize(
        ("mood", "tag"),
        [
            ("whispering", "[whispering]"),
            ("[telling   a secret]", "[telling a secret]"),
        ],
    )
    def test_manual_vibe_reaches_synthesis(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mood: str, tag: str
    ) -> None:
        monkeypatch.chdir(tmp_path)
        config_dir = tmp_path / ".punt-labs" / "vox"
        ConfigStore(config_dir).write_fields(
            {"provider": "elevenlabs", "model": "eleven_v3"}
        )

        runner = CliRunner()
        result = runner.invoke(app, ["vibe", mood])
        assert result.exit_code == 0, result.output

        def synthesize(*_args: object, **_kwargs: object) -> SynthesizeResult:
            return SynthesizeResult(request_id="abc")

        with patch("punt_vox.cli.speech_cli.VoxClientSync") as client:
            client.return_value.synthesize.side_effect = synthesize
            result = runner.invoke(app, ["say", "Hello"])

        assert result.exit_code == 0, result.output
        assert client.return_value.synthesize.call_args.args[1].vibe_tags == tag

    @pytest.mark.parametrize(
        ("mood", "error"),
        [
            (" ", "Mood must contain a spoken delivery cue."),
            ("[]", "Mood must contain a spoken delivery cue."),
            ('say "hi"', "config values must not contain"),
            ("say\nhi", "config values must not contain"),
        ],
    )
    def test_vibe_rejects_invalid_cue(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mood: str, error: str
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )

        result = CliRunner().invoke(app, ["vibe", mood])

        assert result.exit_code == 2, result.output
        assert error in click.unstyle(result.output)
        assert not (tmp_path / "vox.local.md").exists()

    def test_vibe_surfaces_unreadable_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        local = tmp_path / "vox.local.md"
        local.write_bytes(b"\xff")

        result = CliRunner().invoke(app, ["vibe", "whispering"])

        assert result.exit_code == 1
        assert result.stdout == ""
        assert result.stderr == f"Error: {local} is not valid UTF-8\n"
        assert local.read_bytes() == b"\xff"

    def test_vibe_sets_mood(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )

        runner = CliRunner()
        result = runner.invoke(app, ["vibe", "excited"])
        assert result.exit_code == 0
        assert "excited" in result.output
        assert 'vibe: "excited"' in (tmp_path / "vox.local.md").read_text()

    def test_vibe_auto(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        ConfigStore(tmp_path).write_fields({"vibe_tags": "[excited]"})

        runner = CliRunner()
        result = runner.invoke(app, ["vibe", "auto"])
        assert result.exit_code == 0
        assert "auto" in result.output
        local = (tmp_path / "vox.local.md").read_text()
        assert 'vibe_mode: "auto"' in local
        assert 'vibe_tags: ""' in local
        # A mode change resets the nudge cadence to a clean N-prompt runway.
        assert 'vibe_nudge_turns: "0"' in local

    def test_vibe_off(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        ConfigStore(tmp_path).write_fields({"vibe_tags": "[excited]"})

        runner = CliRunner()
        result = runner.invoke(app, ["vibe", "off"])
        assert result.exit_code == 0
        assert "off" in result.output
        local = (tmp_path / "vox.local.md").read_text()
        assert 'vibe_mode: "off"' in local
        assert 'vibe_tags: ""' in local
        assert 'vibe_nudge_turns: "0"' in local


# ---------------------------------------------------------------------------
# notify/speak/voice tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "filename"),
    [
        (["notify", "normal", "--json"], "vox.local.md"),
        (["--json", "speak", "n"], "vox.local.md"),
        (["--json", "vibe", "whispering"], "vox.local.md"),
        (["provider", "elevenlabs", "--json"], "vox.local.md"),
    ],
)
def test_config_edit_invalid_utf8_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, args: list[str], filename: str
) -> None:
    monkeypatch.setattr("punt_vox.cli.enablement.writable_config_dir", lambda: tmp_path)
    monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
    monkeypatch.setattr("punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path))

    def voices(_target: VoiceTarget) -> list[str]:
        return ["demo"]

    client = MagicMock()
    client.voices.side_effect = voices
    monkeypatch.setattr(f"{_CLI}.VoxClientSync", lambda: client)
    config = tmp_path / filename
    config.write_bytes(b"\xff\n")

    result = CliRunner().invoke(app, args)

    assert config.read_bytes() == b"\xff\n"
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {"error": f"{config} is not valid UTF-8"}


class TestUnreadableSettingsFile:
    """A vox.md the commands cannot read is one line naming it, never defaults."""

    _ARGV = (
        ["notify", "continuous"],
        ["speak", "y"],
        ["model"],
        ["provider"],
        ["voice"],
        ["model", "v3"],
        ["provider", "openai"],
        ["voice", "matilda"],
        ["vibe", "excited"],
    )

    @staticmethod
    def _config_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        for name in ("resolve_config_dir", "find_config_dir", "writable_config_dir"):
            monkeypatch.setattr(f"punt_vox.core.dirs.{name}", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", resolver_at(tmp_path)
        )
        return tmp_path / "vox.md"

    @pytest.mark.parametrize("argv", _ARGV, ids=" ".join)
    def test_non_utf8_file_is_refused_by_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_bytes(b"---\nvoice: caf\xe9\n---\n")

        result = CliRunner().invoke(app, argv)

        assert result.exit_code == 1
        assert f"Error: {tracked} is not valid UTF-8" in result.stderr
        assert not (tmp_path / "vox.local.md").exists()

    @pytest.mark.parametrize("argv", _ARGV, ids=" ".join)
    def test_unclosed_fence_is_refused_by_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text("---\nvoice: matilda\n", encoding="utf-8")

        result = CliRunner().invoke(app, argv)

        assert result.exit_code == 1
        assert f"Error: {tracked}: no closing ---" in result.stderr
        assert "Traceback" not in result.stderr
        assert not (tmp_path / "vox.local.md").exists()

    @pytest.mark.parametrize("argv", _ARGV, ids=" ".join)
    def test_directory_in_place_of_file_is_refused_by_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.mkdir()

        result = CliRunner().invoke(app, argv)

        assert result.exit_code == 1
        assert f"Error: {tracked}: not a regular file" in result.stderr
        assert not (tmp_path / "vox.local.md").exists()

    def test_other_os_errors_keep_their_traceback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only an unreadable settings file is a one-line refusal."""
        self._config_in(tmp_path, monkeypatch)

        def denied(*_args: object, **_kwargs: object) -> None:
            raise OSError(13, "Permission denied", "/run/voxd.sock")

        monkeypatch.setattr(
            "punt_vox.core.config.ConfigStore.refuse_unreadable", denied
        )

        result = CliRunner().invoke(app, ["speak", "y"])

        assert isinstance(result.exception, OSError)
        assert "Error: /run/voxd.sock" not in result.stderr

    def test_status_stays_lenient_but_names_the_unreadable_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_bytes(b"---\nvoice: caf\xe9\n---\n")

        result = CliRunner().invoke(app, ["status"])

        assert result.exit_code == 0, result.output
        assert f"settings file unreadable: {tracked} is not valid UTF-8" in (
            result.output
        )

    def test_status_json_names_the_unreadable_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text("---\nvoice: matilda\n", encoding="utf-8")

        result = CliRunner().invoke(app, ["--json", "status"])

        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["settings_unreadable"] == (
            f"{tracked}: no closing ---"
        )

    def test_notify_refused_in_a_nested_repo_touches_nothing(
        self, outside_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refused change leaves the checkout and the inherited file as they were."""
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
        outer = init_repo(outside_repo / "outer")
        inherited = outer / ".punt-labs" / "vox" / "vox.md"
        inherited.parent.mkdir(parents=True)
        inherited.write_bytes(b"---\nvoice: caf\xe9\n---\n")
        inner = init_repo(outer / "inner")
        monkeypatch.chdir(inner)

        result = CliRunner().invoke(app, ["notify", "continuous"])

        assert result.exit_code == 1, result.output
        assert "is not valid UTF-8" in result.stderr
        assert not (inner / ".punt-labs").exists()
        assert not (inner / ".gitignore").exists()
        assert inherited.read_bytes() == b"---\nvoice: caf\xe9\n---\n"

    def test_notify_ignores_an_unreadable_global_file_the_write_never_uses(
        self,
        outside_repo: Path,
        hermetic_home: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A clean repo's write neither reads nor copies the global settings."""
        if os.geteuid() == 0:
            pytest.skip("root can read a mode-000 file")
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", real_writable_config_dir
        )
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", real_writable_config_dir
        )
        global_local = hermetic_home / ".punt-labs" / "vox" / "vox.local.md"
        global_local.parent.mkdir(parents=True)
        global_local.write_text('---\nnotify: "n"\n---\n')
        global_local.chmod(0)
        repo = init_repo(outside_repo / "clean")
        monkeypatch.chdir(repo)
        try:
            result = CliRunner().invoke(app, ["notify", "continuous"])
        finally:
            global_local.chmod(0o600)

        assert result.exit_code == 0, result.output
        assert (repo / ".punt-labs" / "vox" / "vox.local.md").exists()

    def test_status_does_not_take_the_writer_lock(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A held writer lock must not stall status or change what it reports."""
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_bytes(b"---\nvoice: caf\xe9\n---\n")
        lock = ConfigLock(tracked).path
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()

        def refuse(_self: object) -> None:
            raise AssertionError("status took the writer lock")

        monkeypatch.setattr("punt_vox.core.sibling_lock.SiblingLock.held", refuse)

        result = CliRunner().invoke(app, ["status"])

        assert result.exit_code == 0, result.output
        assert "settings file unreadable:" in result.output

    def test_a_file_that_turns_bad_mid_command_is_still_named(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text('---\nprovider: "elevenlabs"\n---\n', encoding="utf-8")

        def corrupt(*_args: object) -> str:
            tracked.write_bytes(b"---\nvoice: caf\xe9\n---\n")
            return "matilda"

        monkeypatch.setattr("punt_vox.core.cascade.Cascade.fetch_first_voice", corrupt)

        result = CliRunner().invoke(app, ["model", "v3"])

        assert result.exit_code == 1
        assert f"Error: {tracked} is not valid UTF-8" in result.stderr

    def test_a_voice_change_names_a_file_that_turns_bad_mid_command(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text(
            '---\nprovider: "elevenlabs"\nmodel: "eleven_v3"\n---\n', encoding="utf-8"
        )

        def corrupt(*_args: object) -> None:
            tracked.write_bytes(b"---\nvoice: caf\xe9\n---\n")

        monkeypatch.setattr(
            "punt_vox.core.voice_roster.VoiceRoster.selection_error", corrupt
        )

        result = CliRunner().invoke(app, ["voice", "matilda"])

        assert result.exit_code == 1
        assert f"Error: {tracked} is not valid UTF-8" in result.stderr

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
    @pytest.mark.parametrize("argv", _ARGV, ids=" ".join)
    def test_a_file_that_will_not_open_is_refused_by_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text("---\nvoice: matilda\n---\n", encoding="utf-8")
        tracked.chmod(0)

        result = CliRunner().invoke(app, argv)

        assert result.exit_code == 1
        assert f"Error: {tracked}: Permission denied" in result.stderr
        assert not (tmp_path / "vox.local.md").exists()

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
    def test_status_stays_lenient_for_a_file_that_will_not_open(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text("---\nvoice: matilda\n---\n", encoding="utf-8")
        tracked.chmod(0)

        result = CliRunner().invoke(app, ["status"])

        assert result.exit_code == 0, result.output
        assert f"settings file unreadable: {tracked}: Permission denied" in (
            result.output
        )

    def test_json_mode_carries_the_same_refusal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tracked = self._config_in(tmp_path, monkeypatch)
        tracked.write_text("---\nvoice: matilda\n", encoding="utf-8")

        result = CliRunner().invoke(app, ["--json", "model"])

        assert result.exit_code == 1
        assert json.loads(result.output) == {"error": f"{tracked}: no closing ---"}


class TestNotifyCommand:
    """`vox notify` sets the per-repo level (normal|continuous), not enablement.

    The y|n|c arm is retired: `n` (off) is now `vox disable`, and the level maps
    to the stored config values (normal->y, continuous->c) so hooks read one
    unchanged contract.
    """

    def test_notify_normal(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", lambda: tmp_path
        )

        runner = CliRunner()
        result = runner.invoke(app, ["notify", "normal"])
        assert result.exit_code == 0
        assert "normal" in result.output.lower()
        assert 'notify: "y"' in (tmp_path / "vox.local.md").read_text()

    def test_notify_continuous(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", lambda: tmp_path
        )

        runner = CliRunner()
        result = runner.invoke(app, ["notify", "continuous"])
        assert result.exit_code == 0
        assert "continuous" in result.output.lower()
        assert 'notify: "c"' in (tmp_path / "vox.local.md").read_text()

    def test_notify_in_nested_repo_writes_inner_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """`vox notify` in a repo inheriting a workspace config writes its own.

        The inner repo's new config carries the inherited values, so only
        ``notify`` (and the ``speak`` it implies) differs; the workspace's
        config is untouched.
        """
        workspace = tmp_path / "workspace"
        (workspace / ".git").mkdir(parents=True)
        outer_config = workspace / ".punt-labs" / "vox" / "vox.md"
        outer_config.parent.mkdir(parents=True)
        outer_config.write_text('---\nnotify: "n"\nvoice: "roger"\n---\n')
        inner = workspace / "inner"
        (inner / ".git").mkdir(parents=True)
        monkeypatch.chdir(inner)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", real_writable_config_dir
        )
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)

        result = CliRunner().invoke(app, ["notify", "continuous"])

        assert result.exit_code == 0, result.output
        assert outer_config.read_text() == '---\nnotify: "n"\nvoice: "roger"\n---\n'
        inner_store = ConfigStore(inner / ".punt-labs" / "vox")
        assert inner_store.read_field("notify") == "c"
        assert inner_store.read_field("speak") == "y"
        assert inner_store.read_field("voice") == "roger"

    def test_notify_then_say_keeps_the_global_provider(
        self, no_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The first local write must not hide the provider set only globally."""
        from punt_vox.core.session_spec import SessionSpec

        home = no_config_dir / "home"
        (home / ".punt-labs" / "vox").mkdir(parents=True)
        (home / ".punt-labs" / "vox" / "vox.md").write_text(
            "---\nprovider: polly\n---\n"
        )
        repo = init_repo(no_config_dir / "repo")
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.chdir(repo)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", real_writable_config_dir
        )

        result = CliRunner().invoke(app, ["notify", "normal"])

        assert result.exit_code == 0, result.output
        assert (repo / ".punt-labs" / "vox" / "vox.local.md").exists()
        assert SessionSpec.for_repo().fill().provider == "polly"

    @pytest.mark.parametrize("in_repo", [True, False], ids=["git", "no-git"])
    def test_first_notify_write_from_subdirectory(
        self, no_config_dir: Path, monkeypatch: pytest.MonkeyPatch, *, in_repo: bool
    ) -> None:
        child = no_config_dir / "a" / "b"
        child.mkdir(parents=True)
        if in_repo:
            # A real repository: git must be able to say the state is not
            # ignored, or the command reports that it could not ask.
            init_repo(no_config_dir)
        else:
            monkeypatch.setattr(
                "punt_vox.core.dirs.find_repo_root", MagicMock(return_value=None)
            )
        relative_config = Path(".punt-labs") / "vox"
        monkeypatch.chdir(child)
        monkeypatch.setattr("punt_vox.core.config.DEFAULT_CONFIG_DIR", relative_config)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", real_writable_config_dir
        )

        result = CliRunner().invoke(app, ["notify", "continuous", "--json"])

        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == {"notify": "c", "speak": "y"}
        expected = (no_config_dir if in_repo else child) / relative_config
        assert list(no_config_dir.rglob("vox.local.md")) == [expected / "vox.local.md"]
        assert ConfigStore(expected).read_field("notify") == "c"

    def test_notify_in_a_repo_git_cannot_read_warns_on_stderr(
        self, no_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The setting is written, stdout stays JSON and stderr says why to look."""
        # A temp root can hold a space (TMPDIR may); this path always does.
        repo = break_head(init_repo(no_config_dir / "my projects" / "repo"))
        monkeypatch.chdir(repo)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", real_writable_config_dir
        )

        result = CliRunner().invoke(app, ["notify", "continuous", "--json"])

        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {"notify": "c", "speak": "y"}
        assert "vox.local.md left trackable" in result.stderr
        # The CLI's log writes the home directory as "~", so match the tail.
        tail = re.escape("my projects/repo")
        assert re.search(
            rf"git check-ignore failed in [^\n]*{tail}: fatal: \S", result.stderr
        )
        assert not (repo / ".gitignore").exists()

    def test_unchanged_provider_in_nested_repo_keeps_inheriting(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Re-selecting the current provider writes nothing, so seeds nothing."""
        workspace = tmp_path / "workspace"
        (workspace / ".git").mkdir(parents=True)
        outer_config = workspace / ".punt-labs" / "vox" / "vox.md"
        outer_config.parent.mkdir(parents=True)
        outer_config.write_text('---\nprovider: "say"\n---\n')
        inner = workspace / "inner"
        (inner / ".git").mkdir(parents=True)
        monkeypatch.chdir(inner)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", real_find_config_dir)
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", real_writable_config_dir
        )

        result = CliRunner().invoke(app, ["provider", "say"])

        assert result.exit_code == 0, result.output
        assert not (inner / ".punt-labs").exists()

    def test_notify_continuous_always_enables_speak(
        self, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        """Continuous always sets speak=y, even when the file already had speak n."""
        import punt_vox.core.config as cfg

        vox_md = tmp_path / "vox.md"
        vox_md.write_text('---\nspeak: "n"\nnotify: "n"\n---\n')
        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", lambda: tmp_path
        )

        runner = CliRunner()
        result = runner.invoke(app, ["notify", "continuous"])
        assert result.exit_code == 0
        text = (tmp_path / "vox.local.md").read_text()
        assert 'speak: "y"' in text
        assert 'notify: "c"' in text

    def test_notify_invalid(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        monkeypatch.setattr(
            "punt_vox.cli.enablement.writable_config_dir", lambda: tmp_path
        )

        runner = CliRunner()
        result = runner.invoke(app, ["notify", "x"])
        # A bad level is a usage error (BadParameter -> exit 2).
        assert result.exit_code == 2


class TestSpeakCommand:
    def test_speak_y(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )

        runner = CliRunner()
        result = runner.invoke(app, ["speak", "y"])
        assert result.exit_code == 0
        assert "voice on" in result.output.lower()

    def test_speak_n(self, tmp_path: Path, monkeypatch: MagicMock) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )

        runner = CliRunner()
        result = runner.invoke(app, ["speak", "n"])
        assert result.exit_code == 0
        assert "chimes" in result.output.lower()


class TestLogCommand:
    """`vox log debug|info` routes through the daemon wire op (INFO-floor clamped)."""

    @patch(f"{_CLI}.VoxClientSync")
    def test_log_debug_routes_through_daemon(self, mock_client_cls: MagicMock) -> None:
        """`vox log debug` sets the DAEMON's level over the wire, not local config."""
        mock_client_cls.return_value.set_log_level.return_value = "debug"

        result = CliRunner().invoke(app, ["log", "debug"])

        assert result.exit_code == 0
        assert "debug logging on" in result.output.lower()
        mock_client_cls.return_value.set_log_level.assert_called_once_with("debug")

    @patch(f"{_CLI}.VoxClientSync")
    def test_log_reports_the_effective_clamped_level(
        self, mock_client_cls: MagicMock
    ) -> None:
        """The label reflects the daemon's EFFECTIVE (clamped) level, not the input."""
        mock_client_cls.return_value.set_log_level.return_value = "info"

        result = CliRunner().invoke(app, ["log", "info"])

        assert result.exit_code == 0
        assert "back to info" in result.output.lower()

    def test_log_rejects_unknown_level(self) -> None:
        result = CliRunner().invoke(app, ["log", "loud"])
        assert result.exit_code == 1
        assert "info or debug" in result.output.lower()

    @patch(f"{_CLI}.VoxClientSync")
    def test_log_daemon_unreachable_exits_nonzero(
        self, mock_client_cls: MagicMock
    ) -> None:
        from punt_vox.core.client_errors import VoxdConnectionError

        mock_client_cls.return_value.set_log_level.side_effect = VoxdConnectionError(
            "refused"
        )

        result = CliRunner().invoke(app, ["log", "debug"])

        assert result.exit_code == 1
        assert "refused" in result.output


@pytest.mark.parametrize(
    ("args", "message", "prefix"),
    [
        (
            ["provider", "definitely-bogus"],
            (
                "unknown provider 'definitely-bogus'. "
                "Allowed: elevenlabs, openai, polly, say, espeak"
            ),
            "Error: ",
        ),
        (
            ["model", "definitely-bogus"],
            "unknown model 'definitely-bogus' for provider 'elevenlabs'",
            "Error: ",
        ),
        (["voice", "@"], "voice name is empty", ""),
        (
            ["voice", "matilda", "--provider", "openai"],
            "Cannot set a voice for 'openai': the active provider is 'elevenlabs'.",
            "Error: ",
        ),
    ],
)
def test_switch_errors_have_one_json_error_key(
    args: list[str], message: str, prefix: str
) -> None:
    runner = CliRunner()
    plain = runner.invoke(app, args)
    assert plain.exit_code == 1
    assert plain.stdout == ""
    assert plain.stderr == f"{prefix}{message}\n"

    machine = runner.invoke(app, [*args, "--json"])
    assert machine.exit_code == 1
    assert machine.stderr == ""
    assert json.loads(machine.stdout) == {"error": message}


@patch(f"{_SETTINGS}.VoxClientSync")
def test_model_roster_failure_has_one_json_error_key(
    mock_client_cls: MagicMock, hermetic_config: Path
) -> None:
    config = hermetic_config / "vox.md"
    original = config.read_text()
    mock_client_cls.return_value.voices.side_effect = VoxdConnectionError(
        "voice roster unavailable"
    )

    result = CliRunner().invoke(app, ["model", "v3", "--json"])

    assert result.exit_code == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == {"error": "voice roster unavailable"}
    assert config.read_text() == original


class TestVoiceCommand:
    """Tests for the extended ``vox voice`` switch command (.3).

    No arg lists the roster (folding in the retired ``vox voices``); a name
    writes to the same ``voice`` field the MCP tool writes, so both surfaces
    agree.
    """

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_set_rejects_unknown_name(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        config = tmp_path / "vox.md"
        original = '---\nprovider: "elevenlabs"\nvoice: "matilda"\n---\n'
        config.write_text(original)
        mock_client_cls.return_value.voices.return_value = ["matilda", "roger"]

        result = CliRunner().invoke(app, ["voice", "nobody"])

        assert result.exit_code == 1, result.output
        assert "Error: Unknown voice 'nobody'. Available: ['matilda', 'roger']" in (
            result.output
        )
        assert config.read_text() == original
        mock_client_cls.return_value.voices.assert_called_once_with(
            VoiceTarget("elevenlabs")
        )

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_set(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        config = tmp_path / "vox.md"
        config.write_text('---\nprovider: "elevenlabs"\n---\n')
        mock_client_cls.return_value.voices.return_value = ["matilda"]

        result = CliRunner().invoke(
            app, ["voice", "@Matilda", "--provider", "ElevenLabs"]
        )

        assert result.exit_code == 0, result.output
        assert "Matilda's here." in result.output
        assert 'voice: "Matilda"' in (tmp_path / "vox.local.md").read_text()

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_set_rejects_provider_change_during_roster_fetch(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        config = tmp_path / "vox.local.md"
        config.write_text('---\nprovider: "elevenlabs"\nvoice: "matilda"\n---\n')
        switched = '---\nprovider: "openai"\nvoice: "alloy"\n---\n'

        def switch_provider(provider: VoiceTarget) -> list[str]:
            assert provider.provider == "elevenlabs"
            config.write_text(switched)
            return ["roger"]

        mock_client_cls.return_value.voices.side_effect = switch_provider
        result = CliRunner().invoke(app, ["voice", "roger"])

        assert result.exit_code == 1, result.output
        assert "the active provider is 'openai'" in result.output
        assert config.read_text() == switched

    @pytest.mark.parametrize("provider", ["elevenlabs", "openai"])
    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_set_raw_id_only_for_elevenlabs(
        self,
        mock_client_cls: MagicMock,
        provider: str,
        tmp_path: Path,
        monkeypatch: MagicMock,
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        config = tmp_path / "vox.md"
        original = f'---\nprovider: "{provider}"\n---\n'
        config.write_text(original)
        mock_client_cls.return_value.voices.return_value = ["alloy"]
        voice_id = "XrExE9yKIg1WjnnlVkGX"

        result = CliRunner().invoke(app, ["voice", voice_id, "--json"])

        if provider == "elevenlabs":
            assert result.exit_code == 0, result.output
            assert json.loads(result.output) == {"voice": voice_id}
            assert f'voice: "{voice_id}"' in (tmp_path / "vox.local.md").read_text()
            mock_client_cls.return_value.voices.assert_not_called()
        else:
            assert result.exit_code == 1, result.output
            assert json.loads(result.output) == {
                "error": f"Unknown voice {voice_id!r}. Available: ['alloy']"
            }
            assert config.read_text() == original

    def test_voice_empty_name_is_bad_parameter(
        self, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        """A lone ``@`` (blank after normalization) is a BadParameter, not a crash."""
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )

        runner = CliRunner()
        result = runner.invoke(app, ["voice", "@"])
        assert result.exit_code != 0

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_no_arg_lists_the_roster(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        (tmp_path / "vox.md").write_text('---\nprovider: "elevenlabs"\n---\n')
        mock_client_cls.return_value.voices.return_value = ["matilda", "roger"]

        runner = CliRunner()
        result = runner.invoke(app, ["voice"])

        assert result.exit_code == 0
        assert "matilda" in result.output
        assert "roger" in result.output

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_no_arg_marks_current(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        (tmp_path / "vox.md").write_text(
            '---\nprovider: "elevenlabs"\nvoice: "roger"\n---\n'
        )
        mock_client_cls.return_value.voices.return_value = ["matilda", "roger"]

        runner = CliRunner()
        result = runner.invoke(app, ["voice"])

        assert result.exit_code == 0
        assert "roger (current)" in result.output

    @pytest.mark.usefixtures("conflicting_provider_environment")
    @pytest.mark.parametrize(
        ("provider_args", "expected"),
        [
            ([], VoiceTarget("elevenlabs", "eleven_v3")),
            (["--provider", "polly"], VoiceTarget("polly")),
        ],
        ids=["repo-default", "explicit-flag"],
    )
    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_provider_ignores_environment(
        self,
        mock_client_cls: MagicMock,
        provider_args: list[str],
        expected: VoiceTarget,
    ) -> None:
        mock_client_cls.return_value.voices.return_value = ["joanna"]

        runner = CliRunner()
        result = runner.invoke(app, ["voice", *provider_args])

        assert result.exit_code == 0
        mock_client_cls.return_value.voices.assert_called_once_with(expected)

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_no_arg_json_carries_names_and_current(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)
        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))
        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )
        (tmp_path / "vox.md").write_text(
            '---\nprovider: "elevenlabs"\nvoice: "matilda"\n---\n'
        )
        mock_client_cls.return_value.voices.return_value = ["matilda", "roger"]

        runner = CliRunner()
        result = runner.invoke(app, ["voice", "--json"])

        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["names"] == ["matilda", "roger"]
        assert data["current"] == "matilda"

    @patch(f"{_SETTINGS}.VoxClientSync")
    def test_voice_no_arg_reports_connection_error(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        from punt_vox.core.client_errors import VoxdConnectionError

        monkeypatch.setattr("punt_vox.core.dirs.find_config_dir", resolver_at(tmp_path))

        monkeypatch.setattr(
            "punt_vox.core.dirs.writable_config_dir", resolver_at(tmp_path)
        )

        (tmp_path / "vox.md").write_text('---\nprovider: "elevenlabs"\n---\n')
        mock_client_cls.return_value.voices.side_effect = VoxdConnectionError("nope")

        runner = CliRunner()
        result = runner.invoke(app, ["voice"])

        assert result.exit_code == 1
        assert "nope" in result.output


class TestVoicesCommandRetired:
    """The retired ``vox voices`` command must be absent (.3)."""

    def test_voices_command_is_absent(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["voices"])
        # typer returns 2 for an unknown command.
        assert result.exit_code == 2


# ---------------------------------------------------------------------------
# stdin input tests (say / record read from a pipe or "-")
# ---------------------------------------------------------------------------


class TestStdinInput:
    @patch(f"{_CLI}.VoxClientSync")
    def test_say_reads_piped_stdin(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_client_cls.return_value.synthesize.return_value = SynthesizeResult(
            request_id="abc"
        )

        runner = CliRunner()
        result = runner.invoke(app, ["say"], input="Build finished\n")

        assert result.exit_code == 0, result.output
        sent = mock_client_cls.return_value.synthesize.call_args.args[0]
        assert sent == "Build finished"

    @patch(f"{_CLI}.VoxClientSync")
    def test_say_dash_reads_stdin(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        from punt_vox.client.results import SynthesizeResult

        monkeypatch.chdir(tmp_path)
        mock_client_cls.return_value.synthesize.return_value = SynthesizeResult(
            request_id="abc"
        )

        runner = CliRunner()
        result = runner.invoke(app, ["say", "-"], input="from dash\n")

        assert result.exit_code == 0, result.output
        sent = mock_client_cls.return_value.synthesize.call_args.args[0]
        assert sent == "from dash"

    def test_say_empty_stdin_fails(
        self, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        monkeypatch.chdir(tmp_path)
        runner = CliRunner()
        result = runner.invoke(app, ["say", "-"], input="")
        assert result.exit_code == 1
        assert "no text on stdin" in result.output


# ---------------------------------------------------------------------------
# version tests
# ---------------------------------------------------------------------------


class TestVersionCommand:
    def test_version(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["version"])
        assert result.exit_code == 0
        assert "vox" in result.output


# ---------------------------------------------------------------------------
# status tests
# ---------------------------------------------------------------------------


class TestStatusCommand:
    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_daemon_running(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        import punt_vox.core.config as cfg

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)

        mock_instance = mock_client_cls.return_value
        mock_instance.health.return_value = HealthStatus.from_wire(
            {"provider": "elevenlabs", "log_level": "debug"}
        )

        runner = CliRunner()
        result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "Daemon:    running\n" in result.output
        assert "Log level: debug\n" in result.output
        mock_instance.health.assert_called_once_with()

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_daemon_not_running(
        self, mock_client_cls: MagicMock, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        import punt_vox.core.config as cfg
        from punt_vox.core.client_errors import VoxdRefusedError

        monkeypatch.setattr(cfg, "DEFAULT_CONFIG_DIR", tmp_path)

        mock_instance = mock_client_cls.return_value
        mock_instance.health.side_effect = VoxdRefusedError("refused")

        runner = CliRunner()
        result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "Daemon:    not running\n" in result.output
        assert "Log level: unknown (daemon not reachable)\n" in result.output
        result = runner.invoke(app, ["status", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output)["log_level"] == "unknown"

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_daemon_did_not_report_level(
        self, mock_client_cls: MagicMock
    ) -> None:
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire({})

        result = CliRunner().invoke(app, ["status"])

        assert result.exit_code == 0
        assert "Daemon:    running\n" in result.output
        assert "Log level: unknown (daemon did not report a level)\n" in result.output

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_daemon_health_unavailable(self, mock_client_cls: MagicMock) -> None:
        mock_client_cls.return_value.health.side_effect = VoxdProtocolError("bad reply")

        result = CliRunner().invoke(app, ["status"])

        assert result.exit_code == 0
        assert "Daemon:    unknown\n" in result.output
        assert "Log level: unknown (daemon health unavailable)\n" in result.output

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_names_the_allowlisted_worker_repos(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Workers: is the daemon's allowlist, by last path segment."""
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire({})
        repos = ["/srv/lux", "/srv/vox-demo"]
        with patch.object(
            WorkerRequests,
            "request",
            new_callable=AsyncMock,
            return_value=repos,
        ) as request:
            result = CliRunner().invoke(app, ["status"])
            as_json = CliRunner().invoke(app, ["status", "--json"])

        assert result.exit_code == 0, result.output
        assert "Workers:   lux, vox-demo\n" in result.output
        payload = json.loads(as_json.output)
        assert payload["worker_repos"] == repos
        assert "worker_repos_error" not in payload
        assert request.await_args_list == [call("repos"), call("repos")]

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_says_how_to_allowlist_when_none_is(
        self, mock_client_cls: MagicMock
    ) -> None:
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire({})
        with patch.object(
            WorkerRequests,
            "request",
            new_callable=AsyncMock,
            return_value=[],
        ):
            result = CliRunner().invoke(app, ["status"])
            as_json = CliRunner().invoke(app, ["status", "--json"])

        assert result.exit_code == 0, result.output
        assert "Workers:   (none allowlisted; run vox worker allow <path>)\n" in (
            result.output
        )
        assert json.loads(as_json.output)["worker_repos"] == []

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_never_reads_the_allowlist_from_local_config(
        self, mock_client_cls: MagicMock
    ) -> None:
        """The daemon's view, never the CLI host's config file."""
        mock_client_cls.return_value.health.side_effect = VoxdRefusedError("refused")
        ConfigStore(ConfigStore.global_dir()).write_fields(
            {"worker_repos": repr(["/srv/vox-demo"])}
        )
        with patch.object(
            WorkerRequests,
            "request",
            new_callable=AsyncMock,
            side_effect=VoxdConnectionError("refused"),
        ):
            result = CliRunner().invoke(app, ["status"])
            as_json = CliRunner().invoke(app, ["status", "--json"])

        assert result.exit_code == 0, result.output
        assert "Workers:   unknown (daemon not reachable)\n" in result.output
        payload = json.loads(as_json.output)
        assert payload["worker_repos"] is None
        assert payload["worker_repos_error"] == "daemon not reachable"

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_reports_a_malformed_worker_allowlist(
        self, mock_client_cls: MagicMock
    ) -> None:
        """A daemon refusal is an error, never an empty allowlist."""
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire({})
        with patch.object(
            WorkerRequests,
            "request",
            new_callable=AsyncMock,
            side_effect=VoxdProtocolError(
                "worker_repos must be a list of repository paths"
            ),
        ):
            result = CliRunner().invoke(app, ["status"])
            as_json = CliRunner().invoke(app, ["status", "--json"])

        assert result.exit_code == 0, result.output
        assert "Workers:   (worker_repos must be a list of repository paths)\n" in (
            result.output
        )
        payload = json.loads(as_json.output)
        assert payload["worker_repos"] is None
        assert payload["worker_repos_error"] == (
            "worker_repos must be a list of repository paths"
        )

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_renders_a_fault_reply_and_a_bad_shape_as_the_error_line(
        self, mock_client_cls: MagicMock
    ) -> None:
        """M8: whatever the daemon answers short of a list is the error line."""
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire({})
        with patch.object(
            WorkerRequests,
            "request",
            new_callable=AsyncMock,
            side_effect=[VoxdProtocolError("vox.md: Permission denied"), "/a"],
        ):
            fault = CliRunner().invoke(app, ["status", "--json"])
            shape = CliRunner().invoke(app, ["status", "--json"])
        assert fault.exit_code == 0, fault.output
        assert json.loads(fault.output)["worker_repos_error"] == (
            "vox.md: Permission denied"
        )
        assert shape.exit_code == 0, shape.output
        payload = json.loads(shape.output)
        assert payload["worker_repos"] is None
        assert payload["worker_repos_error"] == "expected a list of paths"


# ---------------------------------------------------------------------------
# main group tests
# ---------------------------------------------------------------------------


class TestMainGroup:
    def test_help(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        # Structural fact, not a scrape of Rich-wrapped help text: the app
        # is named vox. (Rich soft-wraps the help body at the runner's
        # 80-col width, so substring matches on the rendered output are
        # width-dependent and fail on Linux CI.)
        assert app.info.name == "vox"

    @pytest.mark.parametrize("command", ["say", "voice"])
    def test_provider_help_names_vox_md_default(self, command: str) -> None:
        # The default provider is the repo's vox.md; there is no auto-detect
        # fallback (docs/provider-authority.md), so help must not promise one.
        text = option_help(command, option="--provider")
        assert "auto-detect" not in text
        assert "vox.md" in text
        assert "vox provider <name>" in text

    def test_say_help(self) -> None:
        # ``say`` exposes a --voice option. Assert it against the registered
        # Click parameters rather than the rendered --help table, whose
        # option column Rich soft-wraps at 80 cols on Linux CI.
        assert "--voice" in command_opts("say")

    def test_verbose_flag(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["-v", "--help"])
        assert result.exit_code == 0


# ---------------------------------------------------------------------------
# doctor tests
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("no_elevenlabs_key")
class TestDoctorCommand:
    @pytest.fixture
    def no_elevenlabs_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

    def _run_doctor(
        self,
        tmp_path: Path,
        *,
        args: tuple[str, ...] = ("doctor",),
        ffmpeg_found: bool = True,
        mpv_found: bool = True,
        mpv_version: str = "0.38.0",
        uvx_found: bool = True,
        config_exists: bool = False,
        config_data: dict[str, object] | None = None,
        system_platform: str = "Darwin",
        espeak_found: str | None = None,
        daemon_healthy: bool = True,
        daemon_version: str | None = "4.2.0",
        installed_version: str = "4.2.0",
    ) -> Result:
        """Invoke doctor with controlled mocks.

        ``daemon_version`` and ``installed_version`` default to the same
        value so the mismatch warning does not fire unless the test
        explicitly diverges them. Pass ``daemon_version=None`` to
        simulate a pre-upgrade daemon that predates the health-version
        field.
        """

        def which_side_effect(name: str) -> str | None:
            if name == "ffmpeg" and ffmpeg_found:
                return "/opt/homebrew/bin/ffmpeg"
            if name == "mpv" and mpv_found:
                return "/opt/homebrew/bin/mpv"
            if name == "uvx" and uvx_found:
                return "/usr/local/bin/uvx"
            if name == "tmux":
                return "/usr/bin/tmux"
            if name in ("espeak-ng", "espeak") and espeak_found == name:
                return f"/usr/bin/{name}"
            return None

        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        if config_exists:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(json.dumps(config_data or {}))

        mock_client = MagicMock()
        if daemon_healthy:
            health_payload: dict[str, object] = {
                "provider": "elevenlabs",
                "active_sessions": 2,
                "port": 8421,
                "output_dir": "writable",
            }
            if daemon_version is not None:
                health_payload["daemon_version"] = daemon_version
            mock_client.health.return_value = HealthStatus.from_wire(health_payload)
        else:
            mock_client.health.side_effect = VoxdRefusedError("not running")

        runner = CliRunner()
        _doc = "punt_vox.setup.doctor"
        _mpv = "punt_vox.setup.doctor_mpv"
        _res = "punt_vox.setup.doctor_result"
        with (
            patch(f"{_doc}.shutil.which", side_effect=which_side_effect),
            patch(f"{_mpv}.shutil.which", side_effect=which_side_effect),
            patch(f"{_SYSTEM}.VoxClientSync", return_value=mock_client),
            patch(
                f"{_mpv}.subprocess.run",
                return_value=MagicMock(stdout=f"mpv {mpv_version} Copyright"),
            ),
            patch(
                f"{_doc}.installed_version",
                return_value=installed_version,
            ),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=config_path,
            ),
            patch(f"{_doc}.platform.system", return_value=system_platform),
            patch(f"{_mpv}.platform.system", return_value=system_platform),
            patch("punt_vox.setup.doctor_call_workers.Path") as worker_path,
            # The mic probe and the allowlist are daemon answers; a healthy
            # daemon hears signal and allowlists one repository.
            patch.object(DaemonControl, "request", side_effect=self._daemon_answer),
            # Isolate the config-path helper from the real filesystem.
            patch("punt_vox.setup.desktop_install.Path.home", return_value=tmp_path),
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=None
            ),
        ):
            worker_path.return_value.is_dir.return_value = False
            return runner.invoke(app, args)

    @staticmethod
    async def _daemon_answer(operation: str, **_fields: object) -> object:
        if operation == "probe":
            return {
                "device": "Built-in Microphone",
                "sample_rate_hz": 16_000,
                "peak": 900,
                "samples": 16_000,
                "overflows": 0,
                "platform": "darwin",
            }
        if operation == "cleanup":
            return {"problems": []}
        return ["/Users/me/vox-demo"]

    def test_all_required_pass(self, tmp_path: Path) -> None:
        result = self._run_doctor(tmp_path)
        assert result.exit_code == 0
        assert "\u2713 Python" in result.output
        assert "\u2713 ffmpeg" in result.output
        assert "Daemon: running" in result.output
        assert "ElevenLabs convai_write" in result.output
        assert "Claude login:" in result.output
        assert "tmux:" in result.output
        assert "\u2713 Microphone (voxd): Built-in Microphone" in result.output
        assert "\u2713 Worker repositories: 1 allowlisted (vox-demo)" in result.output
        assert "\u2713 Worker cleanup: finished at daemon start" in result.output
        assert "Echo cancellation: not built in" in result.output

    def test_ffmpeg_missing_fails(self, tmp_path: Path) -> None:
        result = self._run_doctor(tmp_path, ffmpeg_found=False)
        assert result.exit_code == 1
        assert "\u2717 ffmpeg" in result.output

    @pytest.mark.parametrize("args", [("--json", "doctor"), ("doctor", "--json")])
    def test_json_reports_failed_checks(
        self, tmp_path: Path, args: tuple[str, ...]
    ) -> None:
        result = self._run_doctor(tmp_path, args=args, ffmpeg_found=False)
        assert result.exit_code == 1, click.unstyle(result.stderr)
        payload = json.loads(result.stdout)
        assert payload["failed"] == 1
        assert any(
            check["message"].startswith("ffmpeg:") and not check["passed"]
            for check in payload["checks"]
        )

    @pytest.mark.parametrize("args", [("-q", "doctor"), ("doctor", "-q")])
    def test_quiet_suppresses_text_but_preserves_failure(
        self, tmp_path: Path, args: tuple[str, ...]
    ) -> None:
        result = self._run_doctor(tmp_path, args=args, ffmpeg_found=False)
        assert result.exit_code == 1, click.unstyle(result.stderr)
        assert result.output == ""

    def test_verbose_enables_debug_logging(self, tmp_path: Path) -> None:
        with patch("punt_vox.cli.io.configure_client_logging") as configure:
            result = self._run_doctor(tmp_path, args=("doctor", "--verbose"))
        assert result.exit_code == 0, click.unstyle(result.stderr)
        assert "Daemon: running" in result.stdout
        configure.assert_called_with(role="cli", verbose=True)

    def test_verbose_and_quiet_are_mutually_exclusive(self, tmp_path: Path) -> None:
        result = self._run_doctor(tmp_path, args=("doctor", "--verbose", "--quiet"))
        assert result.exit_code == 2
        assert "mutually exclusive" in click.unstyle(result.stderr)

    def test_mpv_missing_fails(self, tmp_path: Path) -> None:
        # mpv is a hard dependency: absence is a red \u2717 and a non-zero exit.
        result = self._run_doctor(tmp_path, mpv_found=False)
        assert result.exit_code == 1
        assert "\u2717 mpv" in result.output
        assert "not found" in result.output

    def test_mpv_too_old_fails(self, tmp_path: Path) -> None:
        # A present mpv below the pinned minimum is a hard error, not a warning.
        result = self._run_doctor(tmp_path, mpv_version="0.30.0")
        assert result.exit_code == 1
        assert "\u2717 mpv" in result.output
        assert "too old" in result.output

    def test_mpv_present_recent_passes(self, tmp_path: Path) -> None:
        result = self._run_doctor(tmp_path, mpv_version="0.38.0")
        assert result.exit_code == 0
        assert "\u2713 mpv: present" in result.output

    def test_uvx_missing_is_optional(self, tmp_path: Path) -> None:
        result = self._run_doctor(tmp_path, uvx_found=False)
        assert result.exit_code == 0
        assert "\u25cb uvx" in result.output

    def test_daemon_not_running_fails(self, tmp_path: Path) -> None:
        result = self._run_doctor(tmp_path, daemon_healthy=False)
        assert result.exit_code == 1
        assert "Daemon: not running" in result.output

    def test_linux_no_keys_no_espeak_warns(self, tmp_path: Path) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ELEVENLABS_API_KEY", None)
            os.environ.pop("OPENAI_API_KEY", None)
            result = self._run_doctor(
                tmp_path, system_platform="Linux", espeak_found=None
            )
        assert result.exit_code == 0
        assert "espeak-ng/espeak: not found" in result.output

    def test_matching_versions_passes_without_warning(self, tmp_path: Path) -> None:
        """Daemon version == installed wheel version: green checkmark, no warn."""
        result = self._run_doctor(
            tmp_path,
            daemon_version="4.2.0",
            installed_version="4.2.0",
        )
        assert result.exit_code == 0
        assert "\u2713 Daemon: running" in result.output
        assert "version 4.2.0" in result.output
        assert "\u26a0" not in result.output

    def test_mismatched_versions_warns_without_failing(self, tmp_path: Path) -> None:
        """Running daemon older than installed wheel: warning, exit code 0.

        Doctor checks version alignment as well as reachability. A stale but
        functional daemon produces a warning without failing the command.
        """
        result = self._run_doctor(
            tmp_path,
            daemon_version="4.1.1",
            installed_version="4.2.0",
        )
        assert result.exit_code == 0
        assert "\u26a0 Daemon: running" in result.output
        assert "version 4.1.1" in result.output
        assert "wheel has 4.2.0" in result.output
        assert "'vox daemon restart'" in result.output
        # The refresh hint must NOT be prefixed with ``sudo``: ``vox
        # daemon restart`` refuses to run as root and invokes sudo
        # internally only for the service-manager calls that need it.
        # A literal copy-paste of the hint must work unprivileged.
        # Built dynamically so the source of this test file does not
        # itself contain the forbidden phrase.
        forbidden_hint = " ".join(["sudo", "vox", "daemon", "restart"])
        assert forbidden_hint not in result.output
        # Summary line should flag the warning count.
        assert "1 warning" in result.output

    def test_mismatched_versions_json_mode(self, tmp_path: Path) -> None:
        """--json output includes the warned count for machine consumption."""
        result = self._run_doctor(
            tmp_path,
            daemon_version="4.1.1",
            installed_version="4.2.0",
        )
        # The helper invokes without --json; re-run with explicit --json flag.
        runner = CliRunner()

        def which_side_effect(name: str) -> str | None:
            if name == "ffmpeg":
                return "/opt/homebrew/bin/ffmpeg"
            if name == "mpv":
                return "/opt/homebrew/bin/mpv"
            if name == "uvx":
                return "/usr/local/bin/uvx"
            return None

        mock_client = MagicMock()
        mock_client.health.return_value = HealthStatus.from_wire(
            {
                "provider": "elevenlabs",
                "active_sessions": 2,
                "port": 8421,
                "daemon_version": "4.1.1",
            }
        )

        # Create Music and output dirs so doctor checks pass.
        (tmp_path / "Music").mkdir(exist_ok=True)
        (tmp_path / "Music" / "vox").mkdir(parents=True, exist_ok=True)

        _doc = "punt_vox.setup.doctor"
        _mpv = "punt_vox.setup.doctor_mpv"
        _res = "punt_vox.setup.doctor_result"
        with (
            patch(f"{_doc}.shutil.which", side_effect=which_side_effect),
            patch(f"{_mpv}.shutil.which", side_effect=which_side_effect),
            patch(
                f"{_mpv}.subprocess.run",
                return_value=MagicMock(stdout="mpv 0.38.0 Copyright"),
            ),
            patch(f"{_SYSTEM}.VoxClientSync", return_value=mock_client),
            patch(f"{_doc}.installed_version", return_value="4.2.0"),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=tmp_path / "nope.json",
            ),
            patch(f"{_doc}.platform.system", return_value="Darwin"),
            patch(f"{_mpv}.platform.system", return_value="Darwin"),
            patch("punt_vox.setup.desktop_install.Path.home", return_value=tmp_path),
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=None
            ),
        ):
            result = runner.invoke(app, ["--json", "doctor"])

        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["warned"] >= 1

    def test_pre_version_daemon_falls_back_to_pass(self, tmp_path: Path) -> None:
        """An older daemon that lacks daemon_version still reports PASS.

        Daemons built before commit 2 do not include daemon_version in
        their health payload. Doctor must not treat that as a mismatch
        — it cannot tell the version, so it cannot warn intelligently.
        Fall back to the existing "Daemon: running" pass.
        """
        result = self._run_doctor(
            tmp_path,
            daemon_version=None,
            installed_version="4.2.0",
        )
        assert result.exit_code == 0
        assert "\u2713 Daemon: running" in result.output
        assert "\u26a0" not in result.output

    # ------------------------------------------------------------------
    # status_kind field
    # ------------------------------------------------------------------

    def test_json_status_kind_pass_warn_fail(self, tmp_path: Path) -> None:
        """--json rows carry status_kind: pass, warn, or fail.

        A version-mismatched daemon triggers a warning row. All other
        passing checks produce pass rows. The test verifies the tri-state
        mapping and confirms the existing ``passed`` boolean is unchanged.
        """
        runner = CliRunner()

        def which_side_effect(name: str) -> str | None:
            if name == "ffmpeg":
                return "/opt/homebrew/bin/ffmpeg"
            if name == "mpv":
                return "/opt/homebrew/bin/mpv"
            if name == "uvx":
                return "/usr/local/bin/uvx"
            return None

        mock_client = MagicMock()
        mock_client.health.return_value = HealthStatus.from_wire(
            {
                "provider": "elevenlabs",
                "active_sessions": 2,
                "port": 8421,
                "daemon_version": "4.1.1",
            }
        )

        # Create Music and output dirs so doctor checks pass.
        (tmp_path / "Music").mkdir(exist_ok=True)
        (tmp_path / "Music" / "vox").mkdir(parents=True, exist_ok=True)

        _doc = "punt_vox.setup.doctor"
        _mpv = "punt_vox.setup.doctor_mpv"
        _res = "punt_vox.setup.doctor_result"
        with (
            patch(f"{_doc}.shutil.which", side_effect=which_side_effect),
            patch(f"{_mpv}.shutil.which", side_effect=which_side_effect),
            patch(
                f"{_mpv}.subprocess.run",
                return_value=MagicMock(stdout="mpv 0.38.0 Copyright"),
            ),
            patch(f"{_SYSTEM}.VoxClientSync", return_value=mock_client),
            patch(f"{_doc}.installed_version", return_value="4.2.0"),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=tmp_path / "nope.json",
            ),
            patch(f"{_doc}.platform.system", return_value="Darwin"),
            patch(f"{_mpv}.platform.system", return_value="Darwin"),
            patch("punt_vox.setup.desktop_install.Path.home", return_value=tmp_path),
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=None
            ),
        ):
            result = runner.invoke(app, ["--json", "doctor"])

        assert result.exit_code == 0
        data = json.loads(result.output)
        checks = data["checks"]

        # Every row must carry status_kind.
        for row in checks:
            assert "status_kind" in row, f"missing status_kind: {row}"
            assert row["status_kind"] in ("pass", "warn", "fail", "skip")

        # The daemon mismatch row is a warning.
        warn_rows = [r for r in checks if r["status_kind"] == "warn"]
        assert len(warn_rows) >= 1
        for wr in warn_rows:
            assert wr["passed"] is False

        # Passing rows have passed=True.
        pass_rows = [r for r in checks if r["status_kind"] == "pass"]
        assert len(pass_rows) >= 1
        for pr in pass_rows:
            assert pr["passed"] is True

    def test_json_status_kind_fail_row(self, tmp_path: Path) -> None:
        """A hard-failure row (daemon not running) has status_kind == fail."""
        runner = CliRunner()

        def which_side_effect(name: str) -> str | None:
            if name == "ffmpeg":
                return "/opt/homebrew/bin/ffmpeg"
            if name == "mpv":
                return "/opt/homebrew/bin/mpv"
            if name == "uvx":
                return "/usr/local/bin/uvx"
            return None

        from punt_vox.core.client_errors import VoxdConnectionError

        mock_client = MagicMock()
        mock_client.health.side_effect = VoxdConnectionError("not running")

        # Create Music and output dirs so doctor checks pass.
        (tmp_path / "Music").mkdir(exist_ok=True)
        (tmp_path / "Music" / "vox").mkdir(parents=True, exist_ok=True)

        _doc = "punt_vox.setup.doctor"
        _mpv = "punt_vox.setup.doctor_mpv"
        _res = "punt_vox.setup.doctor_result"
        with (
            patch(f"{_doc}.shutil.which", side_effect=which_side_effect),
            patch(f"{_mpv}.shutil.which", side_effect=which_side_effect),
            patch(
                f"{_mpv}.subprocess.run",
                return_value=MagicMock(stdout="mpv 0.38.0 Copyright"),
            ),
            patch(f"{_SYSTEM}.VoxClientSync", return_value=mock_client),
            patch(f"{_doc}.installed_version", return_value="4.2.0"),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=tmp_path / "nope.json",
            ),
            patch(f"{_doc}.platform.system", return_value="Darwin"),
            patch(f"{_mpv}.platform.system", return_value="Darwin"),
            patch("punt_vox.setup.desktop_install.Path.home", return_value=tmp_path),
            patch(
                "punt_vox.setup.doctor_guide_files.find_repo_root", return_value=None
            ),
        ):
            result = runner.invoke(app, ["--json", "doctor"])

        # exit_code 1 because daemon is a required check
        assert result.exit_code == 1
        data = json.loads(result.output)
        fail_rows = [r for r in data["checks"] if r["status_kind"] == "fail"]
        assert len(fail_rows) >= 1
        for fr in fail_rows:
            assert fr["passed"] is False


# ---------------------------------------------------------------------------
# install tests (marketplace)
# ---------------------------------------------------------------------------


class TestInstallCommand:
    @pytest.fixture(autouse=True)
    def _redirect_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Redirect ``Path.home()`` so no install test can reach the real home."""
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

    def test_install_success(self) -> None:
        runner = CliRunner()
        with (
            patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
            patch(f"{_SYSTEM}.subprocess.run") as mock_run,
            patch(
                "punt_vox.setup.service.installer.ServiceInstaller.install",
                return_value="voxd running",
            ),
        ):
            mock_run.return_value = MagicMock(returncode=0)
            result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        assert "Restart Claude Code" in result.output

    def test_install_no_claude(self) -> None:
        runner = CliRunner()
        with patch(f"{_SYSTEM}.shutil.which", return_value=None):
            result = runner.invoke(app, ["install"])

        assert result.exit_code != 0

    def test_install_reports_plugin_failure_with_exit_code(self) -> None:
        """A failed ``claude plugin install`` names the command and its status."""
        with (
            patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
            patch(f"{_SYSTEM}.subprocess.run") as mock_run,
        ):
            mock_run.return_value = MagicMock(returncode=2)
            result = CliRunner().invoke(app, ["install"])

        assert result.exit_code == 1
        assert "Restart Claude Code" not in result.output
        assert result.stderr == (
            "Error: 'claude plugin install vox@punt-labs' exited 2.\n"
        )

    def test_install_degrades_when_launchctl_fails(self) -> None:
        """macOS bring-up failure (LaunchctlError) skips gracefully, exit 0.

        On a GUI-less/CI macOS host ``launchctl bootstrap`` fails; the
        launchd backend now raises ``LaunchctlError`` (a ``RuntimeError``,
        not ``CalledProcessError``). Daemon registration is best-effort, so
        the plugin install must still succeed rather than propagate a
        traceback.
        """
        from punt_vox.setup.service.launchctl_query import LaunchctlError

        runner = CliRunner()
        with (
            patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
            patch(f"{_SYSTEM}.subprocess.run") as mock_run,
            patch(
                "punt_vox.setup.service.installer.ServiceInstaller.install",
                side_effect=LaunchctlError("bootstrap failed: 5"),
            ),
        ):
            mock_run.return_value = MagicMock(returncode=0)
            result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        assert "Skipped" in result.output
        assert "Restart Claude Code" in result.output

    def test_install_degrades_when_health_verify_fails(self) -> None:
        """Registered-but-not-serving daemon skips gracefully, exit 0.

        launchctl/systemctl accepts the job but voxd never answers its health
        poll (bad env, broken binary, port contention), so the install
        raises ``ServiceHealthError``. Like the bring-up path, the best-effort
        marketplace install must still succeed rather than propagate a
        traceback. ``vox daemon install`` (a separate command) still fails
        loudly on the same error -- only this command degrades.
        """
        from punt_vox.setup.service.health_verify import ServiceHealthError

        runner = CliRunner()
        with (
            patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
            patch(f"{_SYSTEM}.subprocess.run") as mock_run,
            patch(
                "punt_vox.setup.service.installer.ServiceInstaller.install",
                side_effect=ServiceHealthError("never became reachable within 5s"),
            ),
        ):
            mock_run.return_value = MagicMock(returncode=0)
            result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        assert "Skipped" in result.output
        assert "Restart Claude Code" in result.output

    def test_install_creates_no_claude_md(self, tmp_path: Path) -> None:
        """Install installs software only: no guide, no ``@``-import, anywhere.

        Enable is the sole writer of vox's guidance, and only at repo scope.
        With nothing in the home beforehand, install must leave both the
        user-scope host file and a user-scope guide absent.
        """
        _invoke_cli_with_plugin(["install"])

        assert not (tmp_path / ".claude" / "CLAUDE.md").exists()
        assert not (tmp_path / ".punt-labs" / "vox" / "CLAUDE.md").exists()

    def test_install_leaves_existing_claude_md_byte_identical(
        self, tmp_path: Path
    ) -> None:
        """A pre-existing user ``CLAUDE.md`` and guide stay byte-identical."""
        before = _seed_user_scope_files(tmp_path)

        _invoke_cli_with_plugin(["install"])

        assert _snapshot(before) == before


class TestUninstallCommand:
    @pytest.fixture(autouse=True)
    def _redirect_home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Redirect ``Path.home()`` so no uninstall test can reach the real home."""
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

    def test_uninstall_success(self) -> None:
        runner = CliRunner()
        with (
            patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
            patch(f"{_SYSTEM}.subprocess.run") as mock_run,
        ):
            mock_run.return_value = MagicMock(returncode=0)
            result = runner.invoke(app, ["uninstall"])

        assert result.exit_code == 0
        assert "Uninstalled." in result.output

    def test_uninstall_reports_plugin_failure(self) -> None:
        """A failed ``claude plugin uninstall`` exits 1 and never claims success."""
        runner = CliRunner()
        with (
            patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
            patch(f"{_SYSTEM}.subprocess.run") as mock_run,
        ):
            mock_run.return_value = MagicMock(returncode=3)
            result = runner.invoke(app, ["uninstall"])

        assert result.exit_code == 1
        assert "Uninstalled." not in result.output
        assert result.stderr == (
            "Error: 'claude plugin uninstall vox@punt-labs' exited 3.\n"
        )

    def test_uninstall_leaves_existing_claude_md_byte_identical(
        self, tmp_path: Path
    ) -> None:
        """Uninstall touches no ``CLAUDE.md``; a stale user line is removed by hand."""
        before = _seed_user_scope_files(tmp_path)

        _invoke_cli_with_plugin(["uninstall"])

        assert _snapshot(before) == before


def _invoke_cli_with_plugin(args: list[str]) -> None:
    """Run a plugin-lifecycle command with the claude CLI and daemon stubbed out.

    The ``claude`` subprocess and the system service are the only boundaries
    mocked; everything vox itself would do to the filesystem runs for real.
    """
    with (
        patch(f"{_SYSTEM}.shutil.which", return_value="/usr/bin/claude"),
        patch(f"{_SYSTEM}.subprocess.run") as mock_run,
        patch(
            "punt_vox.setup.service.installer.ServiceInstaller.install",
            return_value="voxd running",
        ),
    ):
        mock_run.return_value = MagicMock(returncode=0)
        result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output


def _seed_user_scope_files(home: Path) -> dict[Path, bytes]:
    """Write a user ``CLAUDE.md`` carrying a stale vox import, plus a stale guide."""
    files = {
        home / ".claude" / "CLAUDE.md": b"# mine\n@~/.punt-labs/vox/CLAUDE.md\n",
        home / ".punt-labs" / "vox" / "CLAUDE.md": b"stale guide\n",
    }
    for path, data in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return files


def _snapshot(files: dict[Path, bytes]) -> dict[Path, bytes]:
    """Re-read every path in *files* so a rewrite or a deletion shows up."""
    return {path: path.read_bytes() for path in files}


# ---------------------------------------------------------------------------
# desktop install / uninstall tests (Claude Desktop MCP registration)
# ---------------------------------------------------------------------------

_UVX = "/usr/local/bin/uvx"


class TestDesktopInstallCommand:
    def test_creates_config_from_scratch(self, tmp_path: Path) -> None:
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        audio_dir = tmp_path / "audio"

        runner = CliRunner()
        mock_creds = MagicMock()
        mock_creds.preferred.return_value = "say"
        mock_creds.api_key_env_vars.return_value = {
            "elevenlabs": "ELEVENLABS_API_KEY",
            "openai": "OPENAI_API_KEY",
        }
        with (
            patch(
                f"{_CLI_DESKTOP}.shutil.which",
                side_effect=lambda name: (  # pyright: ignore[reportUnknownLambdaType]
                    _UVX if name == "uvx" else "/usr/bin/say" if name == "say" else None
                ),
            ),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=config_path,
            ),
            # Design §3.8: ``DesktopInstaller`` asks ``ProviderCredentials``
            # for its preferred provider; stub the answer so the test is
            # independent of the host's shell env and AWS chain.
            patch(
                "punt_vox.setup.desktop_install.ProviderCredentials",
                return_value=mock_creds,
            ),
            patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("OPENAI_API_KEY", None)
            os.environ.pop("ELEVENLABS_API_KEY", None)
            result = runner.invoke(
                app,
                ["desktop", "install", "--output-dir", str(audio_dir)],
            )

        assert result.exit_code == 0
        assert config_path.exists()

        raw = config_path.read_text()
        data = json.loads(raw)
        server = data["mcpServers"]["vox"]
        assert server["command"] == _UVX
        assert server["args"] == [
            "--directory",
            str(config_path.parent / "vox"),
            "--from",
            "punt-vox",
            "vox",
            "mcp",
        ]
        assert server["env"] == {
            "VOX_OUTPUT_DIR": str(audio_dir),
        }
        # PL-PP-4: no provider secret ever lands in the config.
        assert "ELEVENLABS_API_KEY" not in raw
        assert "OPENAI_API_KEY" not in raw

    def test_preserves_other_servers(self, tmp_path: Path) -> None:
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        config_path.parent.mkdir(parents=True)
        existing: dict[str, object] = {
            "mcpServers": {
                "other-server": {"command": "other", "args": []},
            }
        }
        config_path.write_text(json.dumps(existing))

        runner = CliRunner()
        with (
            patch(f"{_CLI_DESKTOP}.shutil.which", return_value=_UVX),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=config_path,
            ),
        ):
            result = runner.invoke(
                app,
                ["desktop", "install", "--output-dir", str(tmp_path / "audio")],
            )

        assert result.exit_code == 0
        data = json.loads(config_path.read_text())
        assert "other-server" in data["mcpServers"]
        assert "vox" in data["mcpServers"]

    def test_elevenlabs_key_never_written_to_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PL-PP-4: an exported ElevenLabs key must not reach the config."""
        secret = "sk-elevenlabs-supersecret"
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        audio_dir = tmp_path / "audio"
        monkeypatch.setenv("ELEVENLABS_API_KEY", secret)

        runner = CliRunner()
        with (
            patch(f"{_CLI_DESKTOP}.shutil.which", return_value=_UVX),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=config_path,
            ),
            # ``providers.platform`` is gone with the auto-detect probe
            # (design §3.3); ``--provider elevenlabs`` names the provider
            # explicitly, so no proposal path runs.
        ):
            result = runner.invoke(
                app,
                [
                    "desktop",
                    "install",
                    "--provider",
                    "elevenlabs",
                    "--output-dir",
                    str(audio_dir),
                ],
            )

        assert result.exit_code == 0
        raw = config_path.read_text()
        assert secret not in raw
        assert "ELEVENLABS_API_KEY" not in raw
        server = json.loads(raw)["mcpServers"]["vox"]
        assert server["env"] == {
            "VOX_OUTPUT_DIR": str(audio_dir),
        }

    def test_missing_key_warns_without_leaking(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Missing credential: register anyway, warn, reveal no secret."""
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        audio_dir = tmp_path / "audio"
        monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

        runner = CliRunner()
        with (
            patch(f"{_CLI_DESKTOP}.shutil.which", return_value=_UVX),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=config_path,
            ),
            patch(
                "punt_vox.setup.desktop_install.keys_env_file",
                return_value=tmp_path / "absent.env",
            ),
            # ``--provider elevenlabs`` is explicit; the auto-detect
            # ``platform`` mock is retired with the probe.
        ):
            result = runner.invoke(
                app,
                [
                    "desktop",
                    "install",
                    "--provider",
                    "elevenlabs",
                    "--output-dir",
                    str(audio_dir),
                ],
            )

        assert result.exit_code == 0
        assert "vox" in json.loads(config_path.read_text())["mcpServers"]
        assert "ELEVENLABS_API_KEY" in result.stderr
        assert "vox daemon install" in result.stderr

    def test_no_credentials_exits_cleanly_no_traceback(self, tmp_path: Path) -> None:
        """``vox desktop install`` with no --provider and no ready credentials
        must exit(1) with a clean stderr message, not a traceback.

        ``DesktopInstaller.detect(None, ...)`` raises ``ValueError`` when
        ``ProviderCredentials.preferred()`` returns None; the CLI wrapper
        must catch that and route through the same
        ``typer.echo(err) + typer.Exit(1)`` convention the rest of
        :class:`DesktopCli` uses. Without the guard the user sees the raw
        Python traceback -- fine for a developer, wrong for a CLI.
        """
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        audio_dir = tmp_path / "audio"

        runner = CliRunner()
        mock_creds = MagicMock()
        mock_creds.preferred.return_value = None
        mock_creds.api_key_env_vars.return_value = {
            "elevenlabs": "ELEVENLABS_API_KEY",
            "openai": "OPENAI_API_KEY",
        }
        with (
            patch(f"{_CLI_DESKTOP}.shutil.which", return_value=_UVX),
            patch(
                "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
                return_value=config_path,
            ),
            patch(
                "punt_vox.setup.desktop_install.ProviderCredentials",
                return_value=mock_creds,
            ),
        ):
            result = runner.invoke(
                app,
                ["desktop", "install", "--output-dir", str(audio_dir)],
            )

        assert result.exit_code == 1
        assert "Error: No TTS provider credentials" in result.stderr
        # No traceback: exception should be intercepted.
        assert "Traceback" not in result.stderr
        assert "ValueError" not in result.stderr


class TestDesktopUninstallCommand:
    def test_removes_vox_entry(self, tmp_path: Path) -> None:
        """``vox desktop uninstall`` removes the vox entry, preserves others."""
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        config_path.parent.mkdir(parents=True)
        existing: dict[str, object] = {
            "mcpServers": {
                "vox": {"command": _UVX, "args": [], "env": {}},
                "other-server": {"command": "other", "args": []},
            }
        }
        config_path.write_text(json.dumps(existing))

        runner = CliRunner()
        with patch(
            "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
            return_value=config_path,
        ):
            result = runner.invoke(app, ["desktop", "uninstall"])

        assert result.exit_code == 0, result.output
        data = json.loads(config_path.read_text())
        assert "vox" not in data["mcpServers"]
        assert "other-server" in data["mcpServers"]
        assert "Removed" in result.output

    def test_missing_config_idempotent(self, tmp_path: Path) -> None:
        """Absent config: reports "nothing to do", exits 0."""
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"

        runner = CliRunner()
        with patch(
            "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
            return_value=config_path,
        ):
            result = runner.invoke(app, ["desktop", "uninstall"])

        assert result.exit_code == 0, result.output
        assert "nothing to do" in result.output

    def test_absent_vox_entry_idempotent(self, tmp_path: Path) -> None:
        """Config exists but no vox entry: idempotent, exits 0."""
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(
            json.dumps({"mcpServers": {"other-server": {"command": "x", "args": []}}})
        )

        runner = CliRunner()
        with patch(
            "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
            return_value=config_path,
        ):
            result = runner.invoke(app, ["desktop", "uninstall"])

        assert result.exit_code == 0
        assert "nothing to do" in result.output
        # Other entries untouched.
        data = json.loads(config_path.read_text())
        assert "other-server" in data["mcpServers"]

    def test_json_output(self, tmp_path: Path) -> None:
        """--json returns {"unregistered": true, "config": ...} on success."""
        config_path = tmp_path / "Claude" / "claude_desktop_config.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(
            json.dumps({"mcpServers": {"vox": {"command": _UVX, "args": []}}})
        )

        runner = CliRunner()
        with patch(
            "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
            return_value=config_path,
        ):
            result = runner.invoke(app, ["desktop", "uninstall", "--json"])

        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["unregistered"] is True


# ---------------------------------------------------------------------------
# Global flag tests
# ---------------------------------------------------------------------------


class TestGlobalFlags:
    def test_short_help_flag(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["-h"])
        assert result.exit_code == 0
        assert "Text-to-speech CLI." in result.output

    def test_quiet_suppresses_version(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["-q", "version"])
        assert result.exit_code == 0
        assert result.output.strip() == ""

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_quiet_suppresses_status(self, mock_client_cls: MagicMock) -> None:
        from punt_vox.core.client_errors import VoxdConnectionError

        mock_instance = mock_client_cls.return_value
        mock_instance.health.side_effect = VoxdConnectionError("not running")

        runner = CliRunner()
        result = runner.invoke(app, ["-q", "status"])
        assert result.exit_code == 0
        assert result.output.strip() == ""

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_json_still_emits_with_quiet(self, mock_client_cls: MagicMock) -> None:
        mock_instance = mock_client_cls.return_value
        mock_instance.health.return_value = HealthStatus.from_wire(
            {"provider": "polly"}
        )

        runner = CliRunner()
        result = runner.invoke(app, ["--json", "-q", "status"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "provider" in data
        assert data["daemon"] == "running"

    def test_verbose_quiet_mutual_exclusion(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["-v", "-q", "version"])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output

    def test_json_after_version(self) -> None:
        """--json works in the natural post-subcommand position."""
        runner = CliRunner()
        result = runner.invoke(app, ["version", "--json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "version" in data

    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_json_after_status(self, mock_client_cls: MagicMock) -> None:
        # Status reads provider from local vox.md, not daemon health. This runner has no
        # provider configured, so the JSON field is unknown.
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire(
            {"log_level": "debug"}
        )
        runner = CliRunner()
        result = runner.invoke(app, ["status", "--json"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert "provider" in data
        assert data["daemon"] == "running"
        assert data["log_level"] == "debug"

    @pytest.mark.parametrize("json_output", [False, True], ids=["text", "json"])
    @patch("punt_vox.setup.desktop_install.platform")
    @patch("punt_vox.cli.daemon.VoxClientSync")
    def test_status_reports_unsupported_desktop(
        self,
        mock_client_cls: MagicMock,
        mock_platform: MagicMock,
        json_output: bool,
    ) -> None:
        mock_platform.system.return_value = "Windows"
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire(
            {"log_level": "debug"}
        )
        result = CliRunner().invoke(
            app, ["status", "--json"] if json_output else ["status"]
        )

        assert result.exit_code == 0, result.exception
        if json_output:
            payload = json.loads(result.stdout)
            assert payload["desktop"] == "platform unsupported"
            assert payload["daemon"] == "running"
            assert payload["log_level"] == "debug"
        else:
            assert "Desktop:   platform unsupported" in result.stdout
            assert "Daemon:    running" in result.stdout
            assert "Log level: debug" in result.stdout

    @pytest.mark.parametrize("json_output", [False, True], ids=["text", "json"])
    @patch(f"{_CLI}.VoxClientSync")
    def test_status_reports_non_utf8_desktop_config(
        self,
        mock_client_cls: MagicMock,
        tmp_path: Path,
        hermetic_config: Path,
        json_output: bool,
    ) -> None:
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire({})
        (hermetic_config / "vox.local.md").write_text(
            "---\nvibe: calm\nvibe_tags: focus\n---\n", encoding="utf-8"
        )
        config_path = tmp_path / "claude_desktop_config.json"
        config_path.write_bytes(b"\xff")
        with patch(
            "punt_vox.setup.desktop_install.DesktopInstaller.config_path",
            return_value=config_path,
        ):
            result = CliRunner().invoke(
                app, ["status", "--json"] if json_output else ["status"]
            )

        assert result.exit_code == 0, result.exception
        if json_output:
            payload = json.loads(result.stdout)
            assert payload["desktop"] == "config unreadable"
            assert payload["vibe"] == "calm"
            assert payload["vibe_tags"] == "focus"
        else:
            assert "Desktop:   config unreadable" in result.stdout
            assert "Vibe:      calm" in result.stdout
            assert "Tags:      focus" in result.stdout

    def test_quiet_after_version(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["version", "--quiet"])
        assert result.exit_code == 0
        assert result.output.strip() == ""

    def test_verbose_quiet_mutual_exclusion_post_subcommand(self) -> None:
        runner = CliRunner()
        result = runner.invoke(app, ["version", "--verbose", "--quiet"])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output

    def test_verbose_quiet_mutual_exclusion_mixed_verbose_pre(self) -> None:
        """--verbose pre-subcommand + --quiet post must still be caught.

        The flags land in different positions (callback vs command), so a
        per-position check saw only one each and let the split bypass the guard.
        """
        runner = CliRunner()
        result = runner.invoke(app, ["--verbose", "version", "--quiet"])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output

    def test_verbose_quiet_mutual_exclusion_mixed_quiet_pre(self) -> None:
        """--quiet pre-subcommand + --verbose post must still be caught."""
        runner = CliRunner()
        result = runner.invoke(app, ["--quiet", "version", "--verbose"])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output


# ---------------------------------------------------------------------------
# daemon status tests
# ---------------------------------------------------------------------------


class TestDaemonStatusCommand:
    """``vox daemon status`` finds voxd the way stop and start do.

    The installed bind and port 8421, a token only from ``serve.token``, and a
    health request only to a visible voxd holding the port -- never
    ``serve.port`` and never ``VOXD_*`` from the shell. A running voxd whose
    ``serve.port`` is missing once read as ``not_running``.
    """

    @staticmethod
    def _status(world: FakeWorld, *args: str) -> tuple[Result, dict[str, object]]:
        with (
            patch("punt_vox.client.endpoint.RunFiles.port", return_value=None),
            patch(
                f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host",
                return_value=lifecycle(world),
            ),
        ):
            result = CliRunner().invoke(app, ["daemon", "status", "--json", *args])
        return result, json.loads(result.output)

    def test_running_voxd_without_serve_port_is_ok_with_its_pid(self) -> None:
        world = FakeWorld()
        world.run_unit(1471111)
        result, payload = self._status(world)
        assert result.exit_code == 0
        assert payload["status"] == "ok"
        assert payload["pid"] == 1471111
        assert payload["port"] == 8421

    def test_json_shape_is_the_health_snapshot(self) -> None:
        world = FakeWorld()
        world.run_unit(100)
        _, payload = self._status(world)
        assert set(payload) == {
            "status",
            "port",
            "pid",
            "daemon_version",
            "uptime_seconds",
            "queued",
            "active_sessions",
        }

    def test_no_voxd_on_the_port_is_not_running(self) -> None:
        result, payload = self._status(FakeWorld())
        assert result.exit_code == 1
        assert payload == {
            "status": "not_running",
            "reason": "no voxd process holds port 8421 and nothing listens on it",
        }

    def test_status_names_an_off_port_voxd_when_not_running(self) -> None:
        """A voxd on the port serve.port names is reported the way stop does."""
        result, payload = self._status(FakeWorld(off_port=frozenset({777})))
        assert result.exit_code == 1
        assert payload["status"] == "not_running"
        assert payload["off_port_pids"] == [777]
        assert "voxd pid 777 on another port" in str(payload["reason"])

    def test_status_visible_voxd_no_reply_is_unresponsive(self) -> None:
        """A visible voxd that does not answer is never "not running"."""
        world = FakeWorld(health_error="voxd has not written serve.token yet")
        world.token_written = False
        world.run_unit(100)
        result, payload = self._status(world)
        assert result.exit_code == 1
        assert payload["status"] == "unresponsive"
        assert payload["pids"] == [100]
        assert "voxd pid 100" in str(payload["reason"])
        assert "serve.token" in str(payload["reason"])

    def test_status_unattributed_listener_is_unknown(self) -> None:
        """A listener vox cannot attribute is unknown, and gets no token."""
        world = FakeWorld(foreign_listener=True)
        result, payload = self._status(world)
        assert result.exit_code == 1
        assert payload["status"] == "unknown"
        assert "port 8421" in str(payload["reason"])
        assert "no visible voxd" in str(payload["reason"])
        assert world.tokens_to == []

    def test_status_unresponsive_text_exits_nonzero(self) -> None:
        world = FakeWorld(token_written=False)
        world.run_unit(100)
        with patch(
            f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host",
            return_value=lifecycle(world),
        ):
            result = CliRunner().invoke(app, ["daemon", "status"])
        assert result.exit_code == 1
        assert "Daemon: unresponsive" in result.output
        assert "serve.token is absent" in result.output

    def test_a_broken_probe_is_unknown_not_not_running(self) -> None:
        world = FakeWorld(probe_error="cannot run fuser: not found (install psmisc)")
        result, payload = self._status(world)
        assert result.exit_code == 1
        assert payload["status"] == "unknown"
        assert "fuser" in str(payload["reason"])

    def test_voxd_token_alone_keeps_the_local_service_path(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only VOXD_HOST/VOXD_PORT name another daemon; a token alone does not."""
        monkeypatch.setenv("VOXD_TOKEN", "shell-token")
        world = FakeWorld()
        world.run_unit(100)
        result, payload = self._status(world)
        assert result.exit_code == 0
        assert payload["pid"] == 100
        assert world.tokens_to == [frozenset({100})]

    # -- : a configured (possibly remote) daemon goes through the client

    @patch(f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host")
    @patch(f"{_CLI_DAEMON}.VoxClientSync")
    def test_honors_voxd_host(
        self,
        mock_client_cls: MagicMock,
        mock_lifecycle: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("VOXD_HOST", "remote.example.com")
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire(
            {"status": "ok", "port": 8421, "uptime_seconds": 12, "active_sessions": 3}
        )
        result = CliRunner().invoke(app, ["daemon", "status"])
        assert result.exit_code == 0
        # No explicit host: VoxClientSync resolves VOXD_HOST itself, so it
        # never targets a hardcoded 127.0.0.1.
        mock_client_cls.assert_called_once_with()
        mock_client_cls.return_value.health.assert_called_once_with()
        mock_lifecycle.assert_not_called()
        assert "127.0.0.1" not in result.output
        assert "8421" in result.output

    @patch(f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host")
    @patch(f"{_CLI_DAEMON}.VoxClientSync")
    def test_honors_voxd_port(
        self,
        mock_client_cls: MagicMock,
        mock_lifecycle: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("VOXD_HOST", raising=False)
        monkeypatch.setenv("VOXD_PORT", "9000")
        mock_client_cls.return_value.health.return_value = HealthStatus.from_wire(
            {"port": 9000}
        )
        result = CliRunner().invoke(app, ["daemon", "status"])
        assert result.exit_code == 0
        mock_client_cls.assert_called_once_with()
        mock_lifecycle.assert_not_called()

    @staticmethod
    def _remote_status(
        failure: Exception, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[Result, dict[str, object]]:
        """Run ``daemon status --json`` against VOXD_HOST whose health fails."""
        monkeypatch.setenv("VOXD_HOST", "remote.example.com")
        with patch(f"{_CLI_DAEMON}.VoxClientSync") as mock_client_cls:
            mock_client_cls.return_value.health.side_effect = failure
            result = CliRunner().invoke(app, ["daemon", "status", "--json"])
        return result, json.loads(result.output)

    def test_remote_refused_is_not_running(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Only a refused connection means nothing is there."""
        refused = VoxdRefusedError("Cannot connect to voxd: Connection refused")
        result, payload = self._remote_status(refused, monkeypatch)
        assert result.exit_code == 1
        assert payload["status"] == "not_running"
        assert "refused" in str(payload["reason"])

    def test_remote_rejection_is_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A peer that answered "no" is there: never not_running."""
        rejected = VoxdRejectionError("unauthorized")
        result, payload = self._remote_status(rejected, monkeypatch)
        assert result.exit_code == 1
        assert payload["status"] == "unknown"
        assert "unauthorized" in str(payload["reason"])

    def test_remote_connect_timeout_is_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        timed_out = VoxdConnectionError(
            "Cannot connect to voxd at ws://remote:8421/ws: "
            "timed out during opening handshake"
        )
        result, payload = self._remote_status(timed_out, monkeypatch)
        assert result.exit_code == 1
        assert payload["status"] == "unknown"
        assert "opening handshake" in str(payload["reason"])

    def test_remote_handshake_rejection_is_unknown_not_a_traceback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A real listener refusing the WebSocket handshake with HTTP 403."""
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            port = server.getsockname()[1]

            def answer_403() -> None:
                conn, _ = server.accept()
                with conn:
                    request = b""
                    while b"\r\n\r\n" not in request:
                        request += conn.recv(4096)
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")

            answerer = threading.Thread(target=answer_403)
            answerer.start()
            monkeypatch.setenv("VOXD_HOST", "127.0.0.1")
            monkeypatch.setenv("VOXD_PORT", str(port))
            monkeypatch.setenv("VOXD_TOKEN", "wrong")
            result = CliRunner().invoke(app, ["daemon", "status", "--json"])
            answerer.join(timeout=5.0)
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert payload["status"] == "unknown"
        assert "403" in str(payload["reason"])

    def test_a_malformed_voxd_port_is_unknown_not_not_running(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``VOXD_PORT=abc vox daemon status``: the override is broken, which
        says nothing about whether a daemon runs."""
        monkeypatch.delenv("VOXD_HOST", raising=False)
        monkeypatch.setenv("VOXD_PORT", "abc")
        result = CliRunner().invoke(app, ["daemon", "status", "--json"])
        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert payload["status"] == "unknown"
        assert "VOXD_PORT='abc'" in str(payload["reason"])

    def test_remote_protocol_error_is_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        garbled = VoxdProtocolError("invalid JSON from voxd")
        result, payload = self._remote_status(garbled, monkeypatch)
        assert result.exit_code == 1
        assert payload["status"] == "unknown"

    def test_remote_non_object_json_reply_is_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VOXD_HOST", "127.0.0.1")
        monkeypatch.setenv("VOXD_PORT", "8421")
        ws = AsyncMock()
        ws.transport = MagicMock()
        ws.recv.return_value = "[]"
        with patch(
            "punt_vox.client.transport.websockets.asyncio.client.connect",
            AsyncMock(return_value=ws),
        ):
            result = CliRunner().invoke(app, ["daemon", "status", "--json"])
        ws.send.assert_awaited_once_with(json.dumps({"type": "health"}))
        assert result.exit_code == 1
        assert json.loads(result.output) == {
            "status": "unknown",
            "reason": "expected a JSON object from voxd",
        }

    def test_refused_as_root_exits_2(self) -> None:
        refusal = LifecycleRefusedError("vox daemon must run as your normal user")
        with patch(f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host", side_effect=refusal):
            result = CliRunner().invoke(app, ["daemon", "status"])
        assert result.exit_code == 2

    def test_not_running_text_exits_nonzero(self) -> None:
        with patch(
            f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host",
            return_value=lifecycle(FakeWorld()),
        ):
            result = CliRunner().invoke(app, ["daemon", "status"])
        assert result.exit_code == 1
        assert "not running" in result.output

    def test_json_returns_health_values(self) -> None:
        """--json emits the daemon health snapshot (mic:status daemon block).

        ``provider`` is deliberately absent: the daemon has no provider of its
        own; per-provider readiness lives on the ``provider_status`` op.
        """
        world = FakeWorld()
        world.run_unit(4242, version="4.17.0")
        result, payload = self._status(world)
        assert result.exit_code == 0, result.output
        assert payload["status"] == "ok"
        assert payload["port"] == 8421
        assert payload["pid"] == 4242
        assert "provider" not in payload
        assert payload["daemon_version"] == "4.17.0"

    def test_json_unresponsive_carries_the_refusal(self) -> None:
        """A visible voxd that refuses the request is unresponsive, with the cause."""
        world = FakeWorld(token_written=False)
        world.run_unit(100)
        result, payload = self._status(world)
        assert result.exit_code == 1, result.output
        assert payload["status"] == "unresponsive"
        assert "serve.token is absent" in str(payload["reason"])


# ---------------------------------------------------------------------------
# cache command tests
# ---------------------------------------------------------------------------


class TestCacheCommands:
    """``vox cache status`` / ``clear`` must operate on the DAEMON's cache.

    Both commands route through ``VoxClientSync`` so a remote daemon's
    cache is read or cleared instead of the caller's local cache. The
    client honors ``VOXD_HOST`` / ``VOXD_PORT`` /
    ``VOXD_TOKEN`` like ``vox status`` and ``vox voices``.
    """

    @pytest.mark.parametrize("command", ["status", "clear"])
    @pytest.mark.parametrize("flag", ["--json", "-q", "--quiet", "-v", "--verbose"])
    @pytest.mark.parametrize("global_flag", [False, True])
    @patch(f"{_SYSTEM}.VoxClientSync")
    @patch("punt_vox.cli.io.configure_client_logging")
    def test_output_flags(
        self,
        mock_logging: MagicMock,
        mock_client_cls: MagicMock,
        command: str,
        flag: str,
        global_flag: bool,
    ) -> None:
        from punt_vox.client.results import CacheStatus

        cache_path = Path("/daemon/cache")
        mock_client_cls.return_value.cache_status.return_value = CacheStatus(
            entries=4, size_bytes=8192, path=cache_path
        )
        mock_client_cls.return_value.cache_clear.return_value = 9
        args = ["cache", command]
        args.insert(0 if global_flag else len(args), flag)

        result = CliRunner().invoke(app, args)

        assert result.exit_code == 0, click.unstyle(result.stderr)
        if flag == "--json":
            expected = (
                {"entries": 4, "size_bytes": 8192, "path": str(cache_path)}
                if command == "status"
                else {"cleared": 9}
            )
            assert json.loads(result.stdout) == expected
        elif flag in ("-q", "--quiet"):
            assert result.stdout == ""
        else:
            mock_logging.assert_called_with(role="cli", verbose=True)
            expected_text = "Entries: 4" if command == "status" else "Cleared 9"
            assert expected_text in result.stdout

    @pytest.mark.parametrize("command", ["status", "clear"])
    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_trailing_json_reports_daemon_connection_error(
        self, mock_client_cls: MagicMock, command: str
    ) -> None:
        rpc = getattr(mock_client_cls.return_value, f"cache_{command}")
        rpc.side_effect = VoxdConnectionError("refused")

        result = CliRunner().invoke(app, ["cache", command, "--json"])

        assert result.exit_code == 1, click.unstyle(result.stderr)
        assert json.loads(result.stdout) == {"error": "refused"}
        assert result.stderr == ""
        rpc.assert_called_once_with()

    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_status_routes_through_client(self, mock_client_cls: MagicMock) -> None:
        from punt_vox.client.results import CacheStatus

        mock_client_cls.return_value.cache_status.return_value = CacheStatus(
            entries=4, size_bytes=8192, path=Path("/daemon/home/.cache/vox")
        )

        runner = CliRunner()
        result = runner.invoke(app, ["cache", "status"])

        assert result.exit_code == 0
        mock_client_cls.return_value.cache_status.assert_called_once_with()
        assert "4" in result.output
        assert "/daemon/home/.cache/vox" in result.output

    @patch("punt_vox.daemon.quip_cache.cache_status")
    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_status_does_not_touch_local_cache(
        self, mock_client_cls: MagicMock, mock_local_status: MagicMock
    ) -> None:
        from punt_vox.client.results import CacheStatus

        mock_client_cls.return_value.cache_status.return_value = CacheStatus(
            entries=0, size_bytes=0, path=Path("/daemon/cache")
        )

        runner = CliRunner()
        result = runner.invoke(app, ["cache", "status"])

        assert result.exit_code == 0
        # The local-cache read is dead: the CLI never calls cache.cache_status().
        mock_local_status.assert_not_called()

    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_status_daemon_unreachable_exits_nonzero(
        self, mock_client_cls: MagicMock
    ) -> None:
        from punt_vox.core.client_errors import VoxdConnectionError

        mock_client_cls.return_value.cache_status.side_effect = VoxdConnectionError(
            "refused"
        )

        runner = CliRunner()
        result = runner.invoke(app, ["cache", "status"])

        assert result.exit_code == 1
        assert "refused" in result.output

    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_clear_routes_through_client(self, mock_client_cls: MagicMock) -> None:
        mock_client_cls.return_value.cache_clear.return_value = 9

        runner = CliRunner()
        result = runner.invoke(app, ["cache", "clear"])

        assert result.exit_code == 0
        mock_client_cls.return_value.cache_clear.assert_called_once_with()
        assert "9" in result.output

    @patch("punt_vox.daemon.quip_cache.cache_clear")
    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_clear_does_not_touch_local_cache(
        self, mock_client_cls: MagicMock, mock_local_clear: MagicMock
    ) -> None:
        mock_client_cls.return_value.cache_clear.return_value = 0

        runner = CliRunner()
        result = runner.invoke(app, ["cache", "clear"])

        assert result.exit_code == 0
        # The remote daemon owns the cache: the CLI never calls cache.cache_clear().
        mock_local_clear.assert_not_called()

    @patch(f"{_SYSTEM}.VoxClientSync")
    def test_clear_daemon_unreachable_exits_nonzero(
        self, mock_client_cls: MagicMock
    ) -> None:
        from punt_vox.core.client_errors import VoxdConnectionError

        mock_client_cls.return_value.cache_clear.side_effect = VoxdConnectionError(
            "refused"
        )

        runner = CliRunner()
        result = runner.invoke(app, ["cache", "clear"])

        assert result.exit_code == 1
        assert "refused" in result.output


# ---------------------------------------------------------------------------
# daemon start / stop / restart -- emit the LifecycleReport, exit its code
# ---------------------------------------------------------------------------

_LOG = "/home/u/.punt-labs/vox/logs/vox.log"


def _report(
    verb: LifecycleVerb,
    outcome: LifecycleOutcome,
    *,
    detail: str = "",
    pid: int | None = None,
    previous_pid: int | None = None,
) -> LifecycleReport:
    return LifecycleReport(
        verb=verb,
        outcome=outcome,
        port=8421,
        log_path=_LOG,
        detail=detail,
        pid=pid,
        previous_pid=previous_pid,
    )


class TestDaemonLifecycleCommands:
    """Each verb runs one ``DaemonLifecycle`` method and reports it verbatim."""

    @staticmethod
    def _invoke(
        verb: LifecycleVerb, report: LifecycleReport, *args: str
    ) -> tuple[Result, MagicMock]:
        lifecycle = MagicMock()
        getattr(lifecycle, verb).return_value = report
        with patch(
            f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host", return_value=lifecycle
        ):
            result = CliRunner().invoke(app, ["daemon", verb, *args])
        return result, lifecycle

    @pytest.mark.parametrize(
        ("verb", "outcome"),
        [
            ("stop", LifecycleOutcome.STOPPED),
            ("start", LifecycleOutcome.STARTED),
            ("restart", LifecycleOutcome.RESTARTED),
        ],
    )
    def test_json_emits_the_report_and_exits_zero(
        self, verb: LifecycleVerb, outcome: LifecycleOutcome
    ) -> None:
        report = _report(verb, outcome, pid=500, previous_pid=100)
        result, lifecycle = self._invoke(verb, report, "--json")
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == report.to_json()
        getattr(lifecycle, verb).assert_called_once_with()

    @pytest.mark.parametrize("verb", ["stop", "start", "restart"])
    def test_failure_exits_with_the_report_code(self, verb: LifecycleVerb) -> None:
        report = _report(verb, LifecycleOutcome.TIMEOUT, detail="still active")
        result, _ = self._invoke(verb, report, "--json")
        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert (payload["outcome"], payload["ok"]) == ("timeout", False)

    def test_text_names_the_outcome_and_log(self) -> None:
        report = _report("stop", LifecycleOutcome.TIMEOUT, detail="still active")
        result, _ = self._invoke("stop", report)
        assert result.exit_code == 1
        assert "vox daemon stop failed: timeout" in result.output
        assert _LOG in result.output

    def test_text_stopped_names_previous_pid(self) -> None:
        report = _report("stop", LifecycleOutcome.STOPPED, previous_pid=1471111)
        result, _ = self._invoke("stop", report)
        assert result.exit_code == 0
        assert "voxd stopped (was pid 1471111)" in result.output

    @pytest.mark.parametrize("verb", ["stop", "start", "restart"])
    def test_refused_exits_2(self, verb: str) -> None:
        """Root or an unsupported OS is a usage error: exit 2, nothing touched."""
        refusal = LifecycleRefusedError("vox daemon must run as your normal user")
        with patch(f"{_CLI_DAEMON}.DaemonLifecycle.for_this_host", side_effect=refusal):
            result = CliRunner().invoke(app, ["daemon", verb])
        assert result.exit_code == 2
        assert "normal user" in result.output

    def test_daemon_verb_set(self) -> None:
        """The daemon group: install, uninstall, start, stop, restart, status."""
        group = DaemonCli.typer_app(MagicMock(), MagicMock())
        verbs = {c.name for c in group.registered_commands}
        assert verbs == {"install", "uninstall", "start", "stop", "restart", "status"}

    @pytest.mark.parametrize(
        ("argv", "rotate"),
        [
            pytest.param([], False, id="default-keeps-stored-keys"),
            pytest.param(["--rotate-keys"], True, id="rotate-keys"),
        ],
    )
    def test_install_passes_rotate_keys_to_the_service(
        self,
        argv: list[str],
        rotate: bool,
    ) -> None:
        """``--rotate-keys`` is the only way install replaces a stored key."""
        with patch(f"{_CLI_DAEMON}.ServiceInstaller") as installer:
            installer.return_value.install.return_value = "ok"
            result = CliRunner().invoke(app, ["daemon", "install", *argv])
        assert result.exit_code == 0
        installer.return_value.install.assert_called_once_with(rotate_keys=rotate)

    @pytest.mark.parametrize(
        ("verb", "key", "target"),
        [
            ("install", "installed", "install"),
            ("uninstall", "uninstalled", "uninstall"),
        ],
    )
    def test_install_failure_json_is_a_payload_not_a_traceback(
        self, verb: str, key: str, target: str
    ) -> None:
        """A failed install/uninstall emits ``{key: false, reason}``."""
        failure = SystemExit("vox daemon install failed: launchctl bootstrap")
        with patch(f"{_CLI_DAEMON}.ServiceInstaller") as installer:
            getattr(installer.return_value, target).side_effect = failure
            result = CliRunner().invoke(app, ["daemon", verb, "--json"])
        assert result.exit_code == 1
        payload = json.loads(result.output)
        assert payload[key] is False
        assert "launchctl bootstrap" in payload["reason"]

    @pytest.mark.parametrize(
        ("verb", "key", "target"),
        [
            ("install", "installed", "install"),
            ("uninstall", "uninstalled", "uninstall"),
        ],
    )
    def test_install_success_json_reports_the_message(
        self, verb: str, key: str, target: str
    ) -> None:
        """A successful install/uninstall emits ``{key: true, message}``."""
        with patch(f"{_CLI_DAEMON}.ServiceInstaller") as installer:
            getattr(installer.return_value, target).return_value = "voxd done"
            result = CliRunner().invoke(app, ["daemon", verb, "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output) == {key: True, "message": "voxd done"}
