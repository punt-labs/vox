"""Client entry points must not load the daemon or the provider SDKs."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.subprocess

SRC = Path(__file__).resolve().parents[1] / "src"

CLIENT_ENTRY_POINTS = (
    "punt_vox.client",
    "punt_vox.client_sync",
    "punt_vox.hook_cli",
    "punt_vox.__main__",
    "punt_vox.server",
)

# Top-level packages that only the daemon side may load.
FORBIDDEN_SDKS = ("boto3", "botocore", "elevenlabs", "openai", "pydub", "sounddevice")
# vox packages that only the daemon side may load.
FORBIDDEN_VOX_PACKAGES = ("punt_vox.providers", "punt_vox.voxd")

# Runs *body* in a fresh interpreter, checks the interpreter imported this
# repo's punt_vox and not an installed copy, then prints every loaded module.
_PROBE = """
import sys
{body}
import punt_vox
assert punt_vox.__file__.startswith({src!r}), punt_vox.__file__
print("\\n".join(sorted(sys.modules)))
"""

RUNTIME_PROBES = {
    "vox --help": """
from typer.testing import CliRunner
from punt_vox.__main__ import app
result = CliRunner().invoke(app, ["--help"])
assert result.exit_code == 0, result.output
""",
    "vox version": """
from typer.testing import CliRunner
from punt_vox.__main__ import app
result = CliRunner().invoke(app, ["version"])
assert result.exit_code == 0, result.output
""",
    "vox hook stop with no daemon": """
from typer.testing import CliRunner
from punt_vox.__main__ import app
payload = '{"hook_event_name": "Stop", "session_id": "probe"}'
result = CliRunner().invoke(app, ["hook", "stop"], input=payload)
assert result.exit_code == 0, (result.exit_code, result.output, result.exception)
""",
    "mcp server object": """
from punt_vox.server import mcp
assert mcp.name
""",
    "teardown budget": """
from punt_vox.commands.voice_call_teardown import TeardownBudget
assert TeardownBudget.seconds() > 0
""",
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
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(SRC),
            **(extra_env or {}),
        },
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
    leaked = _leaks(loaded)
    assert not leaked, f"importing {module} loaded: {leaked[:8]}"


@pytest.mark.parametrize("name", RUNTIME_PROBES)
def test_client_path_loads_no_daemon_or_sdk(name: str, tmp_path: Path) -> None:
    loaded = _loaded_modules(RUNTIME_PROBES[name], tmp_path)
    leaked = _leaks(loaded)
    assert not leaked, f"running {name!r} loaded: {leaked[:8]}"


def test_provider_credential_proposal_with_an_elevenlabs_key_set(
    tmp_path: Path,
) -> None:
    """Proposing a provider with an ElevenLabs key set loads no provider SDK.

    With no ElevenLabs or OpenAI key, ``preferred()`` checks AWS credentials
    through boto3, which loads it, by design; this test covers the path that
    must stay light, where a key answers before the AWS check runs.
    """
    loaded = _loaded_modules(
        """
from punt_vox.provider_credentials import ProviderCredentials
assert ProviderCredentials().preferred() == "elevenlabs"
""",
        tmp_path,
        {"ELEVENLABS_API_KEY": "dummy"},
    )
    leaked = _leaks(loaded)
    assert not leaked, f"proposing a provider loaded: {leaked[:8]}"
