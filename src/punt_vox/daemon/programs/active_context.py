"""The backing context of the one active playback source -- which album a part is in.

The daemon plays a single :class:`ActiveSelection` at a time. It names a
Part's album and file through :meth:`find`, and the context says where they are.
The mutable :class:`ActiveContext` is the one slot the single control-channel
writer swaps, so the player never sees a half-swapped context.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.format import Format
from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.daemon.programs.part_location import PartLocation

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.core.types.programs.playback_fault import PlaybackFault
    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.selection import SelectedPart, Selection

__all__ = ["ActiveContext", "ActiveSelection"]


@final
class ActiveSelection:
    """The immutable context backing a consume-only replay over a Selection.

    The parts are read from the selection when a part is looked up, so a track
    finished after ``play`` is found like the rest.
    """

    __slots__ = ("_kind", "_label", "_selection", "_title")
    _selection: Selection
    _label: str
    _title: str | None
    _kind: Format

    # ``title`` is None when the replay has no name but its label.
    def __new__(
        cls,
        selection: Selection,
        label: str,
        title: str | None = None,
        kind: Format = Format.PLAYLIST,
    ) -> Self:
        """Create an active selection."""
        self = super().__new__(cls)
        self._selection = selection
        self._label = label
        self._title = title
        self._kind = kind
        return self

    @property
    def kind(self) -> Format:
        """Return the kind of program this is, whose settings it plays with."""
        return self._kind

    @property
    def selection(self) -> Selection:
        """Return the parts this replay plays."""
        return self._selection

    def find(self, part: Part) -> SelectedPart:
        """Return the track that plays as ``part``, with its album's locator.

        Raises:
            ValueError: If the part is not in the selection.
        """
        for selected in self._selection:
            if selected.playable == part:
                return selected
        msg = f"part {part.identity!r} is not in the selection"
        raise ValueError(msg)

    @property
    def name(self) -> ProgramName:
        """Return the replay's handle: an album's locator, or the radio's label."""
        return ProgramName(self._label)

    # None when the replay has no name but its label.
    @property
    def title(self) -> str | None:
        """Return what people call the replay."""
        return self._title


@final
class ActiveContext:
    """The single mutable slot holding the active source's backing context.

    Written only by the control-channel's sole consumer (via a switch signal),
    so the swap is atomic against every read -- the service calls
    :meth:`find` between the writer's serialised commands, never mid-swap.
    """

    __slots__ = ("_current", "_ended_by", "_root")
    _current: ActiveSelection | None
    _ended_by: PlaybackFault | None  # None while a program plays or when it ended well
    _root: Path

    def __new__(cls, root: Path) -> Self:
        """Create an idle context over the albums in the folder *root*."""
        self = super().__new__(cls)
        self._current = None
        self._ended_by = None
        self._root = root
        return self

    @property
    def current(self) -> ActiveSelection | None:
        """Return the active context, or ``None`` when the daemon is idle."""
        return self._current

    def switch(self, active: ActiveSelection) -> None:
        """Make ``active`` the backing context of the one animated source."""
        self._current = active
        self._ended_by = None

    # None is the documented "nothing went wrong" contract, here and in ``ended_by``.
    def clear(self, fault: PlaybackFault | None = None) -> None:
        """Drop the context back to idle; *fault* is why its last track did not play."""
        self._current = None
        self._ended_by = fault

    @property
    def ended_by(self) -> PlaybackFault | None:
        """Return the fault that ended the last program, while nothing plays."""
        return self._ended_by

    def find(self, part: Part) -> SelectedPart:
        """Return the track of the active source that plays as ``part``.

        Raises:
            RuntimeError: If no source is active.
            ValueError: If the part is not in the active selection.
        """
        return self._require().find(part)

    def locate(self, part: Part) -> PartLocation:
        """Return the album folder and the file name of ``part``.

        The file name comes from the manifest and is not trusted: the player
        checks that it is a regular file inside the folder before it loads it.

        Raises:
            RuntimeError: If no source is active.
            ValueError: If the part is not in the active selection.
        """
        return self.location_of(self.find(part))

    def location_of(self, selected: SelectedPart) -> PartLocation:
        """Return the album folder and the file name of ``selected``."""
        return PartLocation(self._root / selected.locator, selected.part.identity)

    def name(self) -> ProgramName | None:
        """Return the active source's display handle, or ``None`` when idle."""
        return None if self._current is None else self._current.name

    def _require(self) -> ActiveSelection:
        """Return the active context or raise -- callers run only while one is live."""
        if self._current is None:
            msg = "no active source: the daemon holds nothing to play"
            raise RuntimeError(msg)
        return self._current
