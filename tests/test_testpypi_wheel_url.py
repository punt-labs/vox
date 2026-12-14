"""The release job installs exactly the tagged punt-vox wheel from TestPyPI.

``scripts/testpypi_wheel_url.py`` reads TestPyPI's JSON API and prints the URL
of the wheel for the tagged version. It refuses a release with no wheel, or a
wheel whose file name carries another version, with a message naming what is
wrong, so the job never installs the wrong file or fails with a bare
``StopIteration`` traceback.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "testpypi_wheel_url.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("testpypi_wheel_url", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MODULE = _load()
_WHEEL = "https://files.example/punt_vox-5.2.1-py3-none-any.whl"


def _release(*files: dict[str, str]) -> dict[str, object]:
    return {"urls": list(files)}


def _wheel(url: str = _WHEEL) -> dict[str, str]:
    return {
        "packagetype": "bdist_wheel",
        "filename": url.rsplit("/", 1)[1],
        "url": url,
    }


def _sdist() -> dict[str, str]:
    return {
        "packagetype": "sdist",
        "filename": "punt_vox-5.2.1.tar.gz",
        "url": "https://files.example/punt_vox-5.2.1.tar.gz",
    }


def test_the_wheel_url_is_returned() -> None:
    wheel = _MODULE.ReleaseWheel("5.2.1")
    assert wheel.url_from(_release(_sdist(), _wheel())) == _WHEEL


def test_a_release_with_no_wheel_is_named() -> None:
    wheel = _MODULE.ReleaseWheel("5.2.1")
    no_wheel = r"no wheel for punt-vox 5\.2\.1"
    with pytest.raises(_MODULE.WheelLookupError, match=no_wheel):
        wheel.url_from(_release(_sdist()))


def test_a_wheel_of_another_version_is_refused() -> None:
    other = "https://files.example/punt_vox-5.2.0-py3-none-any.whl"
    wheel = _MODULE.ReleaseWheel("5.2.1")
    with pytest.raises(_MODULE.WheelLookupError, match=r"5\.2\.0"):
        wheel.url_from(_release(_wheel(other)))


@pytest.mark.parametrize("url", ["", "http://files.example/x.whl"])
def test_a_wheel_without_an_https_url_is_refused(url: str) -> None:
    # An empty or plain-HTTP address would reach uv as the install target.
    entry = _wheel()
    entry["url"] = url
    wheel = _MODULE.ReleaseWheel("5.2.1")
    with pytest.raises(_MODULE.WheelLookupError, match="no https URL"):
        wheel.url_from(_release(entry))


def test_a_malformed_answer_is_refused() -> None:
    wheel = _MODULE.ReleaseWheel("5.2.1")
    with pytest.raises(_MODULE.WheelLookupError, match="no 'urls' list"):
        wheel.url_from({"info": {}})


def test_the_version_is_quoted_into_the_api_url() -> None:
    wheel = _MODULE.ReleaseWheel("5.2.1/../x")
    assert wheel.json_url == "https://test.pypi.org/pypi/punt-vox/5.2.1%2F..%2Fx/json"


@pytest.mark.subprocess
def test_the_script_needs_exactly_one_version() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", str(_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 2
    assert "usage: testpypi_wheel_url.py VERSION" in proc.stderr
