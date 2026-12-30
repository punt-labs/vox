"""``SettingsStore`` -- where the playback settings outlast the daemon."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping

    from punt_vox.core.types.programs.format import Format
    from punt_vox.core.types.programs.playback_settings import PlaybackSettings

__all__ = ["SettingsStore"]


class SettingsStore(Protocol):
    """Read and write the settings of every kind of program."""

    def load(self) -> dict[Format, PlaybackSettings]:
        """Return the kinds that have saved settings; a damaged one is left out.

        Raises:
            OSError: If they cannot be read now.
        """
        ...

    def save(self, settings: Mapping[Format, PlaybackSettings]) -> None:
        """Replace what is saved with *settings*.

        Raises:
            OSError: If they cannot be written.
        """
        ...
