"""Client entry points must not load the daemon or the provider SDKs."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

pytestmark = pytest.mark.subprocess

SRC = Path(__file__).resolve().parents[1] / "src"

CLIENT_ENTRY_POINTS = (
    "punt_vox.client.vox_client",
    "punt_vox.client.sync",
    "punt_vox.plugins.claude_code.hook_cli",
    "punt_vox.__main__",
    "punt_vox.mcp.server",
)

# Top-level packages that only the daemon side may load.
FORBIDDEN_SDKS = ("boto3", "botocore", "elevenlabs", "openai", "pydub", "sounddevice")
# vox packages that only the daemon side may load.
FORBIDDEN_VOX_PACKAGES = ("punt_vox.daemon.providers", "punt_vox.daemon")


class Probe(NamedTuple):
    """Code to run in a fresh interpreter, and the module it must have loaded."""

    module: str
    body: str


# Runs *body* in a fresh interpreter, checks the interpreter imported this
# repo's punt_vox and not an installed copy, then prints every loaded module.
_PROBE = """
import sys
{body}
import punt_vox
assert punt_vox.__file__.startswith({src!r}), punt_vox.__file__
print("\\n".join(sorted(sys.modules)))
"""

# Shared by the CLI probes: a failed command shows its original traceback.
_CLI = """
import traceback
from typer.testing import CliRunner
from punt_vox.__main__ import app


def run(args, stdin=None):
    result = CliRunner().invoke(app, args, input=stdin)
    if result.exit_code != 0:
        detail = (
            "".join(traceback.format_exception(*result.exc_info))
            if result.exc_info
            else result.output
        )
        raise AssertionError(detail)
    return result
"""

# An enabled vox repo at the working directory, written through the config API,
# and a voxd that answers with its settings.
_ENABLED_REPO = """
import json, os
from pathlib import Path
from punt_vox.client.sync import VoxClientSync
from punt_vox.core.config import ConfigStore
from punt_vox.core.types.session_view import SessionView

repo = Path(os.getcwd())
(repo / ".git").mkdir()
ConfigStore(repo / ".punt-labs" / "vox").write_fields(
    {{"notify": "y", "speak": "{speak}"}}
)
payload = json.dumps(
    {{"hook_event_name": "Stop", "session_id": "probe", "cwd": str(repo)}}
)
VoxClientSync.session_view = lambda *_: SessionView(notify="y", speak="{speak}")
"""

RUNTIME_PROBES = {
    "vox --help": Probe("punt_vox.__main__", _CLI + 'run(["--help"])\n'),
    "vox version": Probe("punt_vox.__main__", _CLI + 'run(["version"])\n'),
    "vox hook stop with Voice on": Probe(
        "punt_vox.plugins.claude_code.hooks",
        _CLI
        + _ENABLED_REPO.format(speak="y")
        + """
output = run(["hook", "stop"], payload).output
assert json.loads(output)["decision"] == "block", output
""",
    ),
    "vox hook stop with Voice off": Probe(
        "punt_vox.plugins.claude_code.hooks",
        _CLI
        + _ENABLED_REPO.format(speak="n")
        + """
from unittest.mock import patch

with patch("punt_vox.plugins.claude_code.hooks.subprocess.Popen") as spawn:
    output = run(["hook", "stop"], payload).output
assert spawn.call_count == 1, spawn.call_args_list
assert spawn.call_args.args[0][-2:] == ["_chime", "done"], spawn.call_args
assert output.strip() == "", output
""",
    ),
    "mcp status tool in process": Probe(
        "punt_vox.mcp.server",
        """
import asyncio
from fastmcp import Client
from punt_vox.mcp.server import mcp


async def call_status():
    async with Client(mcp) as client:
        names = {tool.name for tool in await client.list_tools()}
        assert "status" in names, names
        result = await client.call_tool("status", {})
        assert not result.is_error, result


asyncio.run(call_status())
""",
    ),
    "teardown budget": Probe(
        "punt_vox.cli.commands.voice_call_teardown",
        """
from punt_vox.cli.commands.voice_call_teardown import TeardownBudget
assert TeardownBudget().seconds() > 0
""",
    ),
}


def _loaded_modules(
    body: str, home: Path, extra_env: dict[str, str] | None = None
) -> frozenset[str]:
    """Run *body* in a fresh interpreter; return every module it loaded."""
    result = subprocess.run(
        [sys.executable, "-I", "-c", _PROBE.format(body=body, src=str(SRC))],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        cwd=home,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", **(extra_env or {})},
    )
    assert result.returncode == 0, f"probe failed:\n{body}\n{result.stderr}"
    return frozenset(result.stdout.split())


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")


def _leaks(loaded: frozenset[str]) -> list[str]:
    forbidden = (*FORBIDDEN_SDKS, *FORBIDDEN_VOX_PACKAGES)
    return sorted(m for m in loaded if any(_is_under(m, pkg) for pkg in forbidden))


@pytest.mark.parametrize("module", CLIENT_ENTRY_POINTS)
def test_entry_point_import_loads_no_daemon_or_sdk(module: str, tmp_path: Path) -> None:
    loaded = _loaded_modules(
        f"import importlib; importlib.import_module({module!r})", tmp_path
    )
    assert module in loaded, f"{module} is not among the loaded modules"
    leaked = _leaks(loaded)
    assert not leaked, f"importing {module} loaded: {leaked[:8]}"


@pytest.mark.parametrize("name", RUNTIME_PROBES)
def test_client_path_loads_no_daemon_or_sdk(name: str, tmp_path: Path) -> None:
    probe = RUNTIME_PROBES[name]
    loaded = _loaded_modules(probe.body, tmp_path)
    assert probe.module in loaded, f"{name!r} never loaded {probe.module}"
    leaked = _leaks(loaded)
    assert not leaked, f"running {name!r} loaded: {leaked[:8]}"


def test_provider_credential_proposal_with_an_elevenlabs_key_set(
    tmp_path: Path,
) -> None:
    """Proposing a provider with an ElevenLabs key set loads no provider SDK.

    With no ElevenLabs or OpenAI key, or with ``TTS_PROVIDER`` naming polly,
    ``preferred()`` checks AWS credentials through boto3, which loads it, by
    design; this test covers the path that must stay light, where a key answers
    before the AWS check runs.
    """
    loaded = _loaded_modules(
        """
from punt_vox.core.provider_credentials import ProviderCredentials
assert ProviderCredentials().preferred() == "elevenlabs"
""",
        tmp_path,
        {"ELEVENLABS_API_KEY": "dummy"},
    )
    assert "punt_vox.core.provider_credentials" in loaded
    leaked = _leaks(loaded)
    assert not leaked, f"proposing a provider loaded: {leaked[:8]}"
