"""The backing context of the one active playback source -- where its parts live.

The daemon plays a single :class:`ActiveSelection` at a time. It names a
Part's album directory and file through :meth:`locate`, so the player asks the
context, not the source, where a track lives. The mutable
:class:`ActiveContext` is the one slot the single control-channel writer swaps,
so the player never sees a half-swapped context.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.types.programs.identifiers import ProgramName
from punt_vox.daemon.programs.part_location import PartLocation

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.daemon.programs.part import Part
    from punt_vox.daemon.programs.selection import Selection, TrackChoice

__all__ = ["ActiveContext", "ActiveSelection"]


@final
class ActiveSelection:
    """The immutable context backing a consume-only replay over a Selection.

    A selection only resolves each :class:`SelectedPart`'s opaque locator to a
    directory under ``root``. The parts are read from the selection when a
    part is located, so a track finished after ``play`` resolves like the rest.
    """

    __slots__ = ("_label", "_root", "_selection", "_title")
    _root: Path
    _selection: Selection
    _label: str
    _title: str | None

    # ``title`` is None when the replay has no name but its label.
    def __new__(
        cls, root: Path, selection: Selection, label: str, title: str | None = None
    ) -> Self:
        """Create an active selection."""
        self = super().__new__(cls)
        self._root = root
        self._selection = selection
        self._label = label
        self._title = title
        return self

    def choose(self, track: TrackChoice) -> Part:
        """Return the playable part ``track`` names, once its audio file is seen.

        Raises:
            ValueError: If the selection has no such track, or its file is missing.
        """
        chosen = track.pick(self._selection.parts)
        if not (self._root / chosen.locator / chosen.part.identity).is_file():
            msg = f"cannot play {track}: its audio file is missing"
            raise ValueError(msg)
        return chosen.playable

    def locate(self, part: Part) -> PartLocation:
        """Return ``part``'s album directory and its manifest file name.

        The album directory comes from the catalog locator and is trusted. The
        file name is the manifest ``file`` field and is not: the player checks
        it is a regular file inside the album directory before ``loadfile``.

        Raises:
            ValueError: If the part is not in the selection.
        """
        for selected in self._selection:
            if selected.playable == part:
                return PartLocation(
                    self._root / selected.locator, selected.part.identity
                )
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
    so the swap is atomic against every read -- the player asks for
    :meth:`locate` between the writer's serialised commands, never mid-swap.
    """

    __slots__ = ("_current",)
    _current: ActiveSelection | None

    def __new__(cls) -> Self:
        """Create an active context."""
        self = super().__new__(cls)
        self._current = None
        return self

    @property
    def current(self) -> ActiveSelection | None:
        """Return the active context, or ``None`` when the daemon is idle."""
        return self._current

    def switch(self, active: ActiveSelection) -> None:
        """Make ``active`` the backing context of the one animated source."""
        self._current = active

    def clear(self) -> None:
        """Drop the active context back to idle (a replay Selection's ``off``)."""
        self._current = None

    def locate(self, part: Part) -> PartLocation:
        """Return where the active source keeps ``part`` (the player's seam).

        Raises:
            RuntimeError: If no source is active.
            ValueError: If the part is not in the active selection.
        """
        return self._require().locate(part)

    def name(self) -> ProgramName | None:
        """Return the active source's display handle, or ``None`` when idle."""
        return None if self._current is None else self._current.name

    def _require(self) -> ActiveSelection:
        """Return the active context or raise -- callers run only while one is live."""
        if self._current is None:
            msg = "no active source: the daemon holds nothing to play"
            raise RuntimeError(msg)
        return self._current
