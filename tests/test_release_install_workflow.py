"""The release pipeline verifies the install users get, ``call`` extra included.

``install.sh`` installs ``punt-vox[call]``, so the release's install checks --
the TestPyPI ``test-install`` job and the published-package smoke -- install
the same thing. ``test-install`` also proves ``sounddevice`` loads PortAudio on
the Linux runner, which ``vox call`` needs and a bare ``punt-vox`` lacks.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parent.parent
_RELEASE = _ROOT / ".github" / "workflows" / "release.yml"
_SMOKE = _ROOT / "scripts" / "smoke-published.sh"


def _test_install_runs() -> str:
    workflow = yaml.safe_load(_RELEASE.read_text(encoding="utf-8"))
    steps: list[dict[str, object]] = workflow["jobs"]["test-install"]["steps"]
    return "\n".join(str(step["run"]) for step in steps if "run" in step)


def test_testpypi_install_includes_the_call_extra() -> None:
    runs = _test_install_runs()
    assert '"punt-vox[call]==$VERSION"' in runs
    assert '"punt-vox==$VERSION"' not in runs


def test_testpypi_install_proves_sounddevice_loads_portaudio() -> None:
    runs = _test_install_runs()
    assert "sudo timeout -k 10 90 apt-get install -y libportaudio2" in runs
    assert "import sounddevice" in runs


def test_published_smoke_installs_the_call_extra() -> None:
    assert '"punt-vox[call]==$version"' in _SMOKE.read_text(encoding="utf-8")
