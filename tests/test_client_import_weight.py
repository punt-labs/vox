"""Client entry points must not load the daemon or the provider SDKs."""

from __future__ import annotations

import subprocess
import sys

import pytest

pytestmark = pytest.mark.subprocess

CLIENT_ENTRY_POINTS = (
    "punt_vox.client",
    "punt_vox.client_sync",
    "punt_vox.hook_cli",
    "punt_vox.__main__",
    "punt_vox.server",
)

# Top-level packages that are SDKs the daemon alone may load.
FORBIDDEN_SDKS = ("boto3", "elevenlabs", "openai")
# vox packages that only the daemon side may load.
FORBIDDEN_VOX_PACKAGES = ("punt_vox.providers", "punt_vox.voxd")

_PROBE = """
import importlib, sys
importlib.import_module({module!r})
print("\\n".join(sorted(sys.modules)))
"""


def _loaded_modules(module: str) -> frozenset[str]:
    """Import *module* in a fresh interpreter; return every module it loaded."""
    result = subprocess.run(
        [sys.executable, "-I", "-c", _PROBE.format(module=module)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return frozenset(result.stdout.split())


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")


@pytest.mark.parametrize("module", CLIENT_ENTRY_POINTS)
def test_entry_point_loads_no_provider_sdk(module: str) -> None:
    loaded = _loaded_modules(module)
    leaked = sorted(m for m in loaded for sdk in FORBIDDEN_SDKS if _is_under(m, sdk))
    assert not leaked, f"importing {module} loaded provider SDK modules: {leaked[:5]}"


@pytest.mark.parametrize("package", FORBIDDEN_VOX_PACKAGES)
@pytest.mark.parametrize("module", CLIENT_ENTRY_POINTS)
def test_entry_point_loads_no_daemon_side_package(module: str, package: str) -> None:
    loaded = _loaded_modules(module)
    leaked = sorted(m for m in loaded if _is_under(m, package))
    assert not leaked, f"importing {module} loaded {package}: {leaked[:5]}"
