"""The skips and settings of a playback double whose test never uses them."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from punt_vox.core.types.programs import Format, PlaybackSettings, SettingChange

__all__ = ["UnusedPlaybackControls"]


class UnusedPlaybackControls:
    """Fail on every skip and setting: a double inherits this when it needs none."""

    __slots__ = ()

    def skip_back(self) -> bool:  # pragma: no cover - unused
        raise NotImplementedError

    def skip_forward(self) -> bool:  # pragma: no cover - unused
        raise NotImplementedError

    def playback_settings(self, kind: Format) -> PlaybackSettings:  # pragma: no cover
        raise NotImplementedError

    def set_shuffle(
        self, kind: Format, *, on: bool
    ) -> SettingChange:  # pragma: no cover
        raise NotImplementedError

    def set_repeat(
        self, kind: Format, *, on: bool
    ) -> SettingChange:  # pragma: no cover
        raise NotImplementedError

    def set_speed(
        self, kind: Format, speed: float
    ) -> SettingChange:  # pragma: no cover
        raise NotImplementedError
