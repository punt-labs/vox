"""Which ``vox.md`` the durable fields of one config directory are read from."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from punt_vox.core.config_text import ConfigText
from punt_vox.core.config_unreadable_error import ConfigUnreadableError
from punt_vox.core.config_values import ConfigValues

if TYPE_CHECKING:
    from punt_vox.core.frontmatter import Frontmatter
    from punt_vox.core.settings_problems import SettingsProblems

__all__ = ["TrackedConfig"]


@final
class TrackedConfig:
    """A directory's own ``vox.md``, or the global one while it has none.

    A repo that holds only ``vox.local.md`` (the first local write creates it)
    must not lose the provider the user set globally, so durable fields read
    from the global file until the directory has a ``vox.md`` of its own.
    """

    __slots__ = ("_inherited", "_own")

    _own: Frontmatter
    _inherited: Frontmatter

    def __new__(cls, own: Frontmatter, inherited: Frontmatter) -> Self:
        """Pair a directory's ``vox.md`` with the global one it falls back to."""
        self = super().__new__(cls)
        self._own = own
        self._inherited = inherited
        return self

    @property
    def own(self) -> Frontmatter:
        """Return this directory's own ``vox.md``: the file writes go to."""
        return self._own

    def source(
        self,
        *,
        strict: bool = False,
        problems: SettingsProblems | None = None,  # None: nobody asked what failed.
    ) -> Frontmatter:
        """Return the file the durable fields are read from now.

        A strict reader raises ``ConfigUnreadableError`` when this directory's
        own file cannot be probed, never reading the inherited file in its
        place; a lenient one falls back and tells *problems*.
        """
        return (
            self._own
            if self._has_own_file(problems, strict=strict)
            else self._inherited
        )

    def _has_own_file(self, problems: SettingsProblems | None, *, strict: bool) -> bool:
        """Return whether this directory's ``vox.md`` can be probed and exists.

        A file the user cannot even stat (a symlink into a directory they
        cannot traverse) is absent for a lenient read: it falls back, and the
        valid ``vox.local.md`` beside it is still read.
        """
        try:
            return ConfigText(self._own.path).exists()
        except OSError as exc:
            self._refuse_or_note(exc, problems, strict=strict)
            return False

    def _refuse_or_note(
        self, exc: OSError, problems: SettingsProblems | None, *, strict: bool
    ) -> None:
        """Refuse a failed probe (strict), else note it and fall back."""
        path = self._own.path
        refusal = ConfigUnreadableError(exc.errno, exc.strerror, str(path))
        if strict:
            raise refusal from exc
        self._note(refusal, problems)

    def _note(
        self, refusal: ConfigUnreadableError, problems: SettingsProblems | None
    ) -> None:
        """Tell *problems*, when asked, and warn once of the ignored file."""
        path = self._own.path
        if problems is not None:
            problems.note(refusal)
        ConfigValues.warn_once(
            path,
            "unprobeable",
            "Config unreadable, ignoring it: %s (%s)",
            path,
            refusal,
        )
