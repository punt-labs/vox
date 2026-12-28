"""The player's live health slot -- written by the loop, read by status.

The immutable :class:`PlaybackFault` value and its ``PlaybackFaultKind`` tag are
the wire shape and live in :mod:`punt_vox.core.types.programs.playback_fault`; this
module holds the mutable slot a fault stands in. The playback loop writes one, for
the loads, and the mpv supervisor another, for the process.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.playback_fault import PlaybackFault, PlaybackFaultKind

if TYPE_CHECKING:
    from punt_vox.daemon.programs.change_signal import ChangeSignal
    from punt_vox.daemon.programs.part import Part

__all__ = ["FaultSlot", "PlaybackFault", "PlaybackFaultKind", "PlaybackHealth"]


@final
class FaultSlot:
    """One standing fault, announced on the change signal when it changes.

    Faults come and go without a command, so nothing else tells a window that its
    words about playback are out of date. Standing an equal fault again, as a retry
    does, is not a change.
    """

    __slots__ = ("_changes", "_fault")
    _fault: PlaybackFault | None  # None means healthy -- the documented contract
    _changes: ChangeSignal | None  # None until the service attaches its signal

    def __new__(cls) -> Self:
        """Create a healthy slot that announces to nobody yet."""
        self = super().__new__(cls)
        self._fault = None
        self._changes = None
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired after each change of the fault."""
        self._changes = changes

    # None is the documented "healthy" contract, here and in ``fault``.
    def stand(self, fault: PlaybackFault | None) -> None:
        """Hold ``fault`` from now on, or none."""
        if fault == self._fault:
            return
        self._fault = fault
        if self._changes is not None:
            self._changes.emit()

    def drop(self) -> None:
        """Forget the fault without a word: the daemon is ending, and plays nothing."""
        self._fault = None

    def stand_process(self, reason: str, kind: PlaybackFaultKind) -> None:
        """Hold a fault of the audio process itself, which names no part."""
        self.stand(PlaybackFault.process_level(reason, kind))

    @property
    def fault(self) -> PlaybackFault | None:
        """Return the standing fault, or ``None`` when healthy."""
        return self._fault


@final
class PlaybackHealth:
    """The player's live health -- written by the loop, read by status.

    ``None`` fault means the player is healthy (the last spawn succeeded, or none
    has been attempted). A recorded fault persists until the next successful spawn
    clears it, so a client polling ``status`` sees a *standing* problem, not a
    single edge that scrolled past in a log.
    """

    __slots__ = ("_slot",)
    _slot: FaultSlot

    def __new__(cls) -> Self:
        """Create a playback health."""
        self = super().__new__(cls)
        self._slot = FaultSlot()
        return self

    def attach_change_signal(self, changes: ChangeSignal) -> None:
        """Wire the signal fired when a fault is recorded or cleared."""
        self._slot.attach_change_signal(changes)

    def record(self, part: Part, reason: str, kind: PlaybackFaultKind) -> None:
        """Record a ``kind`` fault for ``part`` so status can surface it."""
        self._slot.stand(PlaybackFault(part_index=part.index, reason=reason, kind=kind))

    def clear(self) -> None:
        """Clear the fault after a successful spawn (the player recovered)."""
        self._slot.stand(None)

    @property
    def fault(self) -> PlaybackFault | None:
        """Return the standing fault, or ``None`` when the player is healthy."""
        return self._slot.fault
