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
    assert '"punt-vox[call] @ ${WHEEL_URL}"' in runs
    assert '"punt-vox==$VERSION"' not in runs


def test_only_punt_vox_comes_from_testpypi() -> None:
    """Every dependency resolves from PyPI; TestPyPI supplies punt-vox alone.

    Anyone can upload any name to TestPyPI, so resolving dependencies there
    (``--extra-index-url`` with ``unsafe-best-match``) could install a
    squatted ``sounddevice``. The job takes the release wheel's URL from
    TestPyPI's JSON API and installs it with PyPI as the only index.
    """
    runs = _test_install_runs()
    assert 'python -I scripts/testpypi_wheel_url.py "$VERSION"' in runs
    assert "--default-index https://pypi.org/simple/" in runs
    assert "test.pypi.org/simple" not in runs
    assert "--extra-index-url" not in runs
    assert "unsafe-best-match" not in runs


def test_testpypi_install_proves_sounddevice_loads_portaudio() -> None:
    runs = _test_install_runs()
    assert "sudo timeout -k 10 90 apt-get install -y libportaudio2" in runs
    assert "import sounddevice" in runs


def test_published_smoke_installs_the_call_extra() -> None:
    assert '"punt-vox[call]==$version"' in _SMOKE.read_text(encoding="utf-8")
