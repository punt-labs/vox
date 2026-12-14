"""SoundDeviceImport turns a failed sounddevice import into an incomplete install."""

from __future__ import annotations

import pytest

from punt_vox.voxd.sounddevice_import import IncompleteInstallError, SoundDeviceImport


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
