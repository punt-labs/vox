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
