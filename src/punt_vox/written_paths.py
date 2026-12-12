"""The paths an enable or disable writes outside the scope's own markers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.linked_paths import LinkFreePaths

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

__all__ = ["WrittenPaths"]


@final
class WrittenPaths:
    """Every path one scope's enable or disable reads, rewrites or deposits into."""

    __slots__ = ("_exclude_file", "_marker", "_repo_root", "_settings", "_siblings")

    _repo_root: Path
    _marker: Path
    _settings: Path
    _siblings: tuple[Path, ...]
    # None in project scope, which adds no ignore rules to git.
    _exclude_file: Callable[[], Path] | None

    def __new__(
        cls,
        repo_root: Path,
        marker: Path,
        settings: Path,
        siblings: Iterable[Path],
        exclude_file: Callable[[], Path] | None,
    ) -> Self:
        """Bind the scope's *marker* and *settings* paths.

        *siblings* are the other personal-scope files an enable writes (the
        disabled marker and the host); *exclude_file* finds git's exclude file,
        in personal scope only.
        """
        self = super().__new__(cls)
        self._repo_root = repo_root
        self._marker = marker
        self._settings = settings
        self._siblings = tuple(siblings)
        self._exclude_file = exclude_file
        return self

    def deposits(self) -> tuple[Path, ...]:
        """Return the directories vox deposits its own files in, both scopes."""
        punt_labs = self._repo_root / ".punt-labs"
        return (punt_labs / "vox", punt_labs / "local" / "vox")

    def written_files(self) -> tuple[Path, ...]:
        """Return the files outside the deposits that enable or disable rewrite.

        Personal scope also adds ignore rules to git's own exclude file.
        """
        shared = (self._settings, self._repo_root / ".gitignore")
        if self._exclude_file is None:
            return shared
        return (*shared, self._exclude_file())

    def personal_targets(self, deposited: Iterable[Path]) -> tuple[Path, ...]:
        """Return every personal-scope path an enable writes, *deposited* included."""
        return (self._marker, *deposited, *self._siblings, self._settings)

    def refuse_links(self, *paths: Path) -> None:
        """Raise ``ValueError`` when any of *paths* lies behind a link in the repo."""
        LinkFreePaths(self._repo_root, *paths).refuse_links()
