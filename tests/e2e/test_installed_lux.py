"""The installed ``vox`` has the punt-lux that ``uv.lock`` pins, and can draw with it.

The wheel asks only for a range of punt-lux versions, while the lock can pin a commit
that is not published yet. An install that ignores the lock then draws the Music
window with a Lux that lacks what the window uses.
"""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

from .test_installed_mcp import _installed_binary

pytestmark = pytest.mark.e2e

_LOCK = Path(__file__).parents[2] / "uv.lock"
_TIMEOUT = 60.0

_READ_LUX = """
import json
from importlib.metadata import distribution

lux = distribution("punt-lux")
direct_url = lux.read_text("direct_url.json")
origin = ""
if direct_url is not None:
    source = json.loads(direct_url)
    origin = source.get("vcs_info", {}).get("commit_id") or source["url"]
print(json.dumps([lux.version, origin]))
"""

_DRAW_WINDOW = """
from punt_vox.daemon.music_player.player_view import PlayerView
from punt_vox.daemon.music_player.scene import AlbumListScene
from punt_vox.daemon.music_player.window_look import WindowLook

scene = AlbumListScene((), PlayerView.idle()).render_request(WindowLook())
print(*(element["id"] for element in scene.elements))
"""


def _run_installed(code: str, cwd: Path) -> str:
    """Run ``code`` with the installed tool's own Python and return what it prints."""
    python = _installed_binary().resolve().with_name("python")
    done = subprocess.run(
        [str(python), "-I", "-c", code],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def _locked_lux() -> list[str]:
    """Return the version the lock pins, and its commit or an empty string.

    An installed Lux has an empty origin only when it came from a package index: one
    from a folder or a wheel file has that file's URL, so it never equals the lock.
    """
    packages = tomllib.loads(_LOCK.read_text())["package"]
    [lux] = [package for package in packages if package["name"] == "punt-lux"]
    source = cast("dict[str, str]", lux["source"])
    return [lux["version"], source.get("git", "").partition("#")[2]]


def test_the_installed_lux_is_the_locked_one(tmp_path: Path) -> None:
    assert json.loads(_run_installed(_READ_LUX, tmp_path)) == _locked_lux()


def test_the_installed_packages_draw_the_music_window(tmp_path: Path) -> None:
    drawn = _run_installed(_DRAW_WINDOW, tmp_path).split()

    assert drawn == ["music.header", "music.tabs", "music.status"]
