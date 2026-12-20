"""SoundDeviceImport turns a failed sounddevice import into an incomplete install."""

from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest

from punt_vox.daemon.sounddevice_import import IncompleteInstallError, SoundDeviceImport


class TestSoundDeviceImport:
    def test_a_missing_package_names_sounddevice(self) -> None:
        with (
            pytest.raises(IncompleteInstallError, match="the sounddevice package"),
            SoundDeviceImport(),
        ):
            raise ModuleNotFoundError("No module named 'sounddevice'")

    def test_a_missing_library_names_portaudio(self) -> None:
        with (
            pytest.raises(IncompleteInstallError, match="the PortAudio library"),
            SoundDeviceImport(),
        ):
            raise OSError("PortAudio library not found")

    def test_the_loader_s_own_cause_is_kept_in_the_message(self) -> None:
        """A library that is present but cannot load names why, before the advice."""
        cause = "libasound.so.2: cannot open shared object file"
        with (
            pytest.raises(IncompleteInstallError) as caught,
            SoundDeviceImport(),
        ):
            raise OSError(cause)
        assert str(caught.value) == (
            "the vox install is incomplete: the PortAudio library could not be loaded"
            f" ({cause}); re-run install.sh"
        )

    def test_the_import_s_cause_is_kept_in_the_message(self) -> None:
        with (
            pytest.raises(IncompleteInstallError) as caught,
            SoundDeviceImport(),
        ):
            raise ModuleNotFoundError("No module named '_cffi_backend'")
        assert "(No module named '_cffi_backend'); re-run" in str(caught.value)

    def test_the_original_error_stays_chained(self) -> None:
        original = OSError("PortAudio library not found")
        with pytest.raises(IncompleteInstallError) as caught, SoundDeviceImport():
            raise original
        assert caught.value.__cause__ is original

    def test_the_error_is_an_oserror_callers_already_catch(self) -> None:
        with pytest.raises(OSError), SoundDeviceImport():
            raise OSError("PortAudio library not found")

    def test_any_other_error_passes_through_untouched(self) -> None:
        """A PortAudio that loads but will not initialize is not a missing part."""
        with (
            pytest.raises(RuntimeError, match="Error initializing"),
            SoundDeviceImport(),
        ):
            raise RuntimeError("Error initializing PortAudio")

    def test_a_clean_import_raises_nothing(self) -> None:
        with SoundDeviceImport() as block:
            pass
        assert isinstance(block, SoundDeviceImport)

    def test_the_conversion_is_logged_as_an_error_with_its_cause(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with pytest.raises(IncompleteInstallError), SoundDeviceImport():
            raise OSError("PortAudio library not found")
        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        message = (
            "the vox install is incomplete: the PortAudio library is missing"
            " (PortAudio library not found); re-run install.sh"
        )
        assert [r.getMessage() for r in errors] == [message]
        assert errors[0].exc_info is not None

    def test_a_successful_import_logs_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with SoundDeviceImport():
            pass
        assert caplog.records == []


_SRC = Path(__file__).resolve().parent.parent / "src" / "punt_vox"


class _UnwrappedImports(ast.NodeVisitor):
    """Collect runtime ``from sounddevice import`` outside SoundDeviceImport."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._wrapped = 0
        self.found: list[str] = []

    def visit_If(self, node: ast.If) -> None:
        # ``if TYPE_CHECKING:`` imports never run.
        if isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for child in node.orelse:
                self.visit(child)
            return
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        wraps = any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Name)
            and item.context_expr.func.id == "SoundDeviceImport"
            for item in node.items
        )
        self._wrapped += wraps
        self.generic_visit(node)
        self._wrapped -= wraps

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "sounddevice" and not self._wrapped:
            self.found.append(f"{self._path.relative_to(_SRC)}:{node.lineno}")

    def visit_Import(self, node: ast.Import) -> None:
        named = any(alias.name == "sounddevice" for alias in node.names)
        if named and not self._wrapped:
            self.found.append(f"{self._path.relative_to(_SRC)}:{node.lineno}")


def test_every_runtime_sounddevice_import_is_wrapped() -> None:
    """A missing sounddevice or PortAudio is an incomplete install everywhere.

    An unwrapped import would surface the raw ImportError or OSError as a
    device error, and the client would not be told to re-run install.sh.
    """
    unwrapped: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        visitor = _UnwrappedImports(path)
        visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
        unwrapped.extend(visitor.found)
    assert unwrapped == []
