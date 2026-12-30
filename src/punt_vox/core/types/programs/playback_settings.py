"""How programs of one kind play: shuffle, repeat and speed, and changes to them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self, final

from punt_vox.core.types.programs.format import Format

if TYPE_CHECKING:
    from punt_vox.core.types.programs.wire import JsonObject

__all__ = ["PlaybackSettings", "SettingChange", "SettingsRequest"]


@final
@dataclass(frozen=True, slots=True)
class PlaybackSettings:
    """The user's choices for one kind of program; they outlast what plays."""

    SPEEDS: ClassVar[tuple[float, ...]] = tuple(n / 100 for n in range(100, 151, 5))
    """Every speed a program can play at, slowest first."""

    shuffle: bool = False
    repeat: bool = False
    speed: float = 1.0

    def __post_init__(self) -> None:
        """Refuse a speed that is not one of :attr:`SPEEDS`.

        Raises:
            ValueError: If the speed is outside 1.00 to 1.50 or between two steps.
        """
        if self.speed not in self.SPEEDS:
            msg = f"speed must be 1.00 to 1.50 in steps of 0.05, got {self.speed}"
            raise ValueError(msg)

    @property
    def faster(self) -> float:
        """Return the next faster speed, or this one when it is the fastest."""
        return min((s for s in self.SPEEDS if s > self.speed), default=self.speed)

    @property
    def slower(self) -> float:
        """Return the next slower speed, or this one when it is the slowest."""
        return max((s for s in self.SPEEDS if s < self.speed), default=self.speed)

    @property
    def speed_label(self) -> str:
        """Return the speed worded for people: ``1.0x``, ``1.05x``, ``1.1x``."""
        return f"{float(self.speed)}x"

    @property
    def labels(self) -> dict[str, str]:
        """Return each setting by name, worded for people: ``Shuffle: On``."""
        return {
            "shuffle": f"Shuffle: {'On' if self.shuffle else 'Off'}",
            "repeat": f"Repeat: {'On' if self.repeat else 'Off'}",
            "speed": f"Speed: {self.speed_label}",
        }

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form."""
        return {"shuffle": self.shuffle, "repeat": self.repeat, "speed": self.speed}

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build settings from a JSON object.

        Raises:
            ValueError: If a field is missing or has the wrong type, or the speed is
                not one a program can play at.
        """
        return cls(
            shuffle=obj.require_bool("shuffle"),
            repeat=obj.require_bool("repeat"),
            speed=obj.require_number("speed"),
        )


@final
@dataclass(frozen=True, slots=True)
class SettingChange:
    """The settings after a change, and what the user should know about it."""

    settings: PlaybackSettings
    # The sentence saying that the settings are not saved, or not read yet; None once
    # they are.
    warning: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object form: the settings, and the warning or null."""
        return {**self.settings.to_dict(), "warning": self.warning}

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a change from a JSON object.

        Raises:
            ValueError: If a field is missing, malformed, or has the wrong type.
        """
        return cls(PlaybackSettings.from_wire(obj), obj.opt_str("warning"))


@final
@dataclass(frozen=True, slots=True)
class SettingsRequest:
    """One ``program_settings`` command: a kind, and the settings to change.

    A setting that is ``None`` is left as it is. With all three ``None`` the
    command only reports.
    """

    kind: Format
    shuffle: bool | None = None
    repeat: bool | None = None
    speed: float | None = None

    def wire_fields(self) -> dict[str, object]:
        """Return the fields to send; a setting left alone is not one of them."""
        chosen = {"shuffle": self.shuffle, "repeat": self.repeat, "speed": self.speed}
        changes = {name: value for name, value in chosen.items() if value is not None}
        return {"kind": self.kind.value, **changes}

    @property
    def is_question(self) -> bool:
        """Return whether it only reports, and names no setting to change."""
        return self == SettingsRequest(self.kind)

    def followed_by(self, later: SettingsRequest) -> SettingsRequest:
        """Return the one request that does what this one and then *later* do."""
        return SettingsRequest(
            self.kind,
            shuffle=self.shuffle if later.shuffle is None else later.shuffle,
            repeat=self.repeat if later.repeat is None else later.repeat,
            speed=self.speed if later.speed is None else later.speed,
        )

    def applied_to(self, settings: PlaybackSettings) -> PlaybackSettings:
        """Return *settings* with the ones this request names changed.

        Raises:
            ValueError: If the speed is not one a program can play at.
        """
        return PlaybackSettings(
            shuffle=settings.shuffle if self.shuffle is None else self.shuffle,
            repeat=settings.repeat if self.repeat is None else self.repeat,
            speed=settings.speed if self.speed is None else self.speed,
        )

    @classmethod
    def from_wire(cls, obj: JsonObject) -> Self:
        """Build a request from a JSON object.

        Raises:
            ValueError: If the kind is missing or unknown, or a field has the wrong
                type.
        """
        return cls(
            kind=Format(obj.require_str("kind")),
            shuffle=obj.opt_bool("shuffle"),
            repeat=obj.opt_bool("repeat"),
            speed=obj.opt_number("speed"),
        )
