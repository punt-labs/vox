"""The microphone probe report a voxd ``mic_probe`` call returns."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self, cast, final

from punt_vox.core.types.capture import CaptureWindow

__all__ = ["MicProbeReport"]


@final
@dataclass(frozen=True, slots=True)
class MicProbeReport:
    """What the daemon heard when it opened its default input device briefly.

    ``device`` is the input device's name as PortAudio reports it.
    ``platform`` is the daemon's ``sys.platform``: the doctor may run on
    another machine, and the advice for silence depends on where the device
    is. ``window`` is what the capture measured. The report is the daemon's
    evidence; the verdict belongs to the caller, and the evidence is
    read-only.
    """

    device: str
    platform: str
    window: CaptureWindow

    def to_wire(self) -> dict[str, object]:
        """Return the JSON-ready mapping the ``mic_result`` frame carries.

        The frame keeps six flat fields; the window is a grouping on this
        side of the wire only.
        """
        return {
            "device": self.device,
            "sample_rate_hz": self.window.sample_rate_hz,
            "peak": self.window.peak,
            "samples": self.window.samples,
            "overflows": self.window.overflows,
            "platform": self.platform,
        }

    @classmethod
    def from_wire(cls, raw: object) -> Self:
        """Build a report from a daemon reply; raise on a malformed one.

        Raises:
            ValueError: If *raw* is not a mapping with the six report fields.
        """
        if not isinstance(raw, Mapping):
            raise ValueError("mic probe reply is not a mapping")
        # Wire boundary: JSON yields object until each field is narrowed below.
        fields = cast("Mapping[str, object]", raw)
        device = fields.get("device")
        platform = fields.get("platform")
        if not (isinstance(device, str) and isinstance(platform, str)):
            raise ValueError("mic probe reply is missing a report field")
        return cls(
            device=device,
            platform=platform,
            window=CaptureWindow(
                sample_rate_hz=cls._count(fields, "sample_rate_hz"),
                peak=cls._count(fields, "peak"),
                samples=cls._count(fields, "samples"),
                overflows=cls._count(fields, "overflows"),
            ),
        )

    @staticmethod
    def _count(fields: Mapping[str, object], name: str) -> int:
        """Return the integer field *name*, refusing a JSON boolean.

        ``bool`` is a subclass of ``int``, so ``true`` would otherwise read
        as 1 and a malformed reply as a signal verdict.

        Raises:
            ValueError: If the field is absent, a boolean, or not an integer.
        """
        value = fields.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"mic probe reply is missing a report field: {name}")
        return value
