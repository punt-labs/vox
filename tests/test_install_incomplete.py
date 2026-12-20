"""A missing part of the standard install is a broken install, repaired by install.sh.

The normal install includes every extra and system library vox needs, so no
message tells the user to install an extra or a library by hand.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from punt_vox.core.install_incomplete import IncompleteInstall

_SRC = Path(__file__).resolve().parent.parent / "src" / "punt_vox"
_PYPROJECT = _SRC.parent.parent / "pyproject.toml"


def test_the_message_names_what_is_missing_and_the_repair() -> None:
    assert str(IncompleteInstall("the voxd binary")) == (
        "the vox install is incomplete: the voxd binary is missing; re-run install.sh"
    )


def test_the_call_parts_have_their_own_names() -> None:
    assert "the sounddevice package is missing" in str(IncompleteInstall.sounddevice())
    assert "the PortAudio library is missing" in str(IncompleteInstall.portaudio())


def test_a_library_that_is_not_found_is_missing() -> None:
    cause = OSError("PortAudio library not found")
    assert IncompleteInstall.portaudio().because(cause) == (
        "the vox install is incomplete: the PortAudio library is missing"
        " (PortAudio library not found); re-run install.sh"
    )


def test_a_library_that_fails_to_load_is_not_called_missing() -> None:
    cause = OSError("libasound.so.2: cannot open shared object file")
    assert IncompleteInstall.portaudio().because(cause) == (
        "the vox install is incomplete: the PortAudio library could not be loaded"
        " (libasound.so.2: cannot open shared object file); re-run install.sh"
    )


def test_a_package_that_is_not_installed_is_missing() -> None:
    cause = ModuleNotFoundError("No module named 'sounddevice'", name="sounddevice")
    assert "the sounddevice package is missing" in (
        IncompleteInstall.sounddevice().because(cause)
    )


def test_a_missing_dependency_of_the_package_is_not_called_missing() -> None:
    # sounddevice is installed; a module it imports is not.
    cause = ModuleNotFoundError("No module named '_cffi_backend'", name="_cffi_backend")
    assert "the sounddevice package could not be loaded" in (
        IncompleteInstall.sounddevice().because(cause)
    )


def test_a_macos_dependency_not_found_is_not_called_missing() -> None:
    # dyld says "not found" of PortAudio's own dependency, not of PortAudio.
    cause = OSError(
        "dlopen(libportaudio.dylib, 0x0006): Library not loaded: libfoo.dylib;"
        " image not found"
    )
    assert "the PortAudio library could not be loaded" in (
        IncompleteInstall.portaudio().because(cause)
    )


def test_a_package_that_fails_to_import_is_not_called_missing() -> None:
    cause = ImportError("cannot import name 'ffi' from '_sounddevice'")
    assert "the sounddevice package could not be loaded" in (
        IncompleteInstall.sounddevice().because(cause)
    )


def test_the_cause_carries_file_names_not_directories() -> None:
    # The message crosses the wire to any client; the host's directory layout
    # stays in voxd's log, where the chained exception is recorded.
    cause = OSError(
        "/usr/lib/x86_64-linux-gnu/libportaudio.so.2: undefined symbol: snd_pcm_open"
    )
    message = IncompleteInstall.portaudio().because(cause)
    assert "/usr/lib" not in message
    assert "(libportaudio.so.2: undefined symbol: snd_pcm_open)" in message


def _string_literals() -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for path in sorted(_SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found.extend(
            (path, node.value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
    return found


@pytest.mark.parametrize("hand_install", ["punt-vox[call]", "libportaudio2"])
def test_no_source_string_tells_the_user_to_install_a_part(hand_install: str) -> None:
    hits = [
        f"{path.relative_to(_SRC)}: {text!r}"
        for path, text in _string_literals()
        if hand_install in text
    ]
    assert hits == []


def _call_extra_comment() -> str:
    """Return the comment block directly above the ``call`` extra."""
    lines = _PYPROJECT.read_text(encoding="utf-8").splitlines()
    end = next(i for i, line in enumerate(lines) if line.startswith("call = ["))
    start = end
    while start > 0 and lines[start - 1].startswith("#"):
        start -= 1
    return "\n".join(lines[start:end])


def test_the_call_extra_comment_says_the_standard_install_carries_it() -> None:
    comment = _call_extra_comment()
    assert "install.sh" in comment
    assert "PortAudio" in comment
    for stale in ("pip install", "uv sync --extra", "nothing `install.sh` provisions"):
        assert stale not in comment
