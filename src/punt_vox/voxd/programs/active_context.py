"""The backing context of the one active playback source -- where its parts live.

The daemon plays a single :class:`ActiveSelection` at a time. It resolves a
Part to its on-disk ``Path`` through :meth:`locate`, so the player asks the
context, not the source, where a track lives. The mutable
:class:`ActiveContext` is the one slot the single control-channel writer swaps,
so the player never sees a half-swapped context.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from punt_vox.types_programs.identifiers import ProgramName
from punt_vox.voxd.containment import ContainmentRoot

if TYPE_CHECKING:
    from pathlib import Path

    from punt_vox.voxd.programs.part import Part
    from punt_vox.voxd.programs.selection import Selection

__all__ = ["ActiveContext", "ActiveSelection"]

_PART_LABEL: Final = "part name"


@final
class ActiveSelection:
    """The immutable context backing a consume-only replay over a Selection.

    A selection only resolves each :class:`SelectedPart`'s opaque locator to a
    directory under ``root``. The parts are read from the selection when a
    part is located, so a track finished after ``play`` resolves like the rest.
    """

    __slots__ = ("_label", "_root", "_selection")
    _root: Path
    _selection: Selection
    _label: str

    def __new__(cls, root: Path, selection: Selection, label: str) -> Self:
        """Create an active selection."""
        self = super().__new__(cls)
        self._root = root
        self._selection = selection
        self._label = label
        return self

    def locate(self, part: Part) -> Path:
        """Return ``part``'s contained regular file in its album directory (F2).

        The file identity is untrusted (the manifest ``file`` field); it is
        resolved through the shared :class:`ContainmentRoot` gate, so a symlink,
        a directory, an absent name, or one escaping the album directory raises
        ``ValueError`` before the path can reach ``loadfile`` -- the same refusal
        the ``music get`` fetch path applies.

        Raises:
            ValueError: If the part is absent, not regular, a symlink, or outside its
                album.
        """
        # The album directory (from the catalog locator) is trusted; the identity
        # is the manifest ``file`` field and is gated here, at play time.
        for selected in self._selection:
            if selected.playable == part:
                album_dir = self._root / selected.locator
                gate = ContainmentRoot(album_dir, _PART_LABEL)
                return gate.contained_regular_file(selected.part.identity)
        msg = f"part {part.identity!r} is not in the selection"
        raise ValueError(msg)

    @property
    def name(self) -> ProgramName:
        """Return the replay's display handle (the status surface)."""
        return ProgramName(self._label)

    @property
    def locators(self) -> frozenset[str]:
        """Return the albums this selection spans."""
        return self._selection.locators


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

    def locate(self, part: Part) -> Path:
        """Return the active source's on-disk path for ``part`` (the player's seam).

        Raises:
            ValueError: If the part is absent, not regular, a symlink, or outside its
                album.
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
